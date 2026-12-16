"""Yeni sürüm bildirimi (S-71): ajana yalnız GERÇEKTEN yeni bir sürüm varsa, bir kez haber verir.

Tasarım:
- Kaynak: genel deponun `vX.Y.Z` etiketleri (`git ls-remote --tags --refs`; API anahtarı yok, kullanıcı verisi gitmez).
- Kontrol AYRIK süreçtedir (kanca ağa çıkmaz): en çok `guncelleme_aralik_saat` (6 sa, S-114) arayla; sonuç kullanıcı
  önbelleğine yazılır, kanca yalnız onu OKUR.
- Güncelse bağlama HİÇBİR ŞEY eklenmez (sıfır token). Yeni sürüm varsa her sohbetin ilk tur bağlamının EN BAŞINA
  kısa bir blok girer (S-121: oturum başına bir kez; kullanıcı güncelleyene dek her yeni sohbette).
- Kendiliğinden hiçbir şeyi indirip çalıştırmaz (tedarik zinciri). S-114: ajan kullanıcının isteğinden ÖNCE güncellemeyi
  önerir ve ısrar eder; kullanıcı onaylayınca `bellek guncelleme uygula` (etikete ilerlet + update + doctor) çalıştırır.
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
LS_REMOTE_TIMEOUT = 15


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
    cmd = [*_launcher(), "guncelleme", "kontrol", "--vault", str(root)]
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


def bildirim(now: str, kurulu: str | None = None, gosterilen: str | None = None) -> str:
    """Bağlama girecek metin ("" = güncel ya da bu oturumda zaten gösterildi).
    S-121: kısıtlama OTURUM başınadır (`gosterilen` = bu oturumda gösterilen sürüm): önceki küresel 7 günlük susturma,
    bildirimi ilk gören oturum (gece işi, devir, alt ajan) kullanıcının sohbetinden çalıyordu. Kullanıcı
    güncelleyene dek her yeni sohbette bir kez gelir. Metin yalnız doğrulanmış sürüm sayılarından kurulur."""
    yeni_s = yeni_surum(kurulu)
    if not yeni_s or gosterilen == yeni_s:
        return ""
    if durum_oku().get("uydu"):
        # Çok cihazlı kasa (P3): uyduda motoru yönetici günceller, yeni motor senkronla gelir; ajan burada
        # güncellemeyi önermez (`guncelleme uygula` uyduda zaten atlanır).
        return ""
    st = durum_oku()
    st["bildirilen"] = {"surum": yeni_s, "ts": now}  # yalnız bilgi (`bellek guncelleme durum`); susturmaz
    try:
        durum_yaz(st)
    except OSError:
        pass
    cur_s = ".".join(map(str, surum_tuple(kurulu or __version__) or ()))
    # S-114/S-121: ≤ guncelleme_bildirim_max_chars. Kullanıcı onayı şart kalır: ajan önerir ve ısrar eder, kendiliğinden
    # kurmaz. Bildirim yanıtın İLK satırı olmalı: ajanlar onu yanıtın sonuna önemsiz bir not gibi ekliyordu.
    return (f"IMPORTANT - bellek update: {yeni_s} is out (installed {cur_s}). Open your reply with this as its FIRST "
            "line, in the user's language, before anything else; never as a closing side note. Urge them to update "
            "BEFORE the user's request and insist; when they agree run `./bellek guncelleme uygula` "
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


def uygula(root: Path, run=None) -> dict:
    """S-114 + G-05: kullanıcı onayladıktan sonra tek komutla güncelle. Kaynak klon dalın ucuna DEĞİL, en yüksek
    `vX.Y.Z` etiketine ilerletilir (`git fetch --tags` → etiket seç → imza varsa `git verify-tag` → fark özeti →
    `git merge --ff-only <etiket>`); sonra vault'ta `bellek update` (duman testi başarısızsa kendisi geri alır) ve
    yeni motorla `bellek doctor`. Bir adım başarısızsa sonrakiler koşmaz; hiçbir şey sıfırlanmaz ya da silinmez
    (yerel değişiklikli ya da ayrışmış klon = dur). Etiket imzasızsa sonuç `imza: "imzasız"` taşır;
    `BELLEK_GUNCELLEME_IMZA_ZORUNLU=1` imzasız etiketi de reddeder."""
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
    from .vcs import clean_environ
    env = {**clean_environ(), "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
    g = ["git", "-C", str(src)]
    launcher = [sys.executable, str(root / ".bellek" / "motor" / "bin" / "bellek")]
    uyarilar: list[str] = []

    def uyar(ad: str, ileti: str) -> None:
        """Atlanan ama güncellemeyi durdurmayan adım: kod 0 + açık UYARI metni (yerelden devam)."""
        uyarilar.append(ileti)
        adimlar.append({"adim": ad, "kod": 0, "cikti": f"UYARI: {ileti}", "uyari": True})

    # Uzak yoksa ya da fetch düşerse (çevrimdışı, açık depoda yeniden yazılmış etiket "var olan etiketi değiştirir")
    # güncelleme durmaz: yerel klondaki etiketlerle sürer. Yerel klon zaten `bellek update`'in kaynağıdır.
    if not adim("uzaklar", [*g, "remote"], env=env, timeout=30):
        return {"tamam": False, "kaynak": str(src), "adimlar": adimlar}
    adimlar.pop()
    if not son["cikti"].strip():
        uyar("git fetch", "kaynak klonda uzak depo tanımlı değil; fetch atlandı, yerel etiketlerle devam")
    elif not adim("git fetch", [*g, "fetch", "--tags", "--quiet"], env=env, timeout=120):
        neden = son["cikti"].strip().splitlines()[-1:] or ["?"]
        adimlar.pop()
        uyar("git fetch", f"fetch başarısız ({neden[0][:300]}); uzaktan bir şey alınmadı, yerel etiketlerle devam")
    if not adim("etiketler", [*g, "tag", "--list", "v*"], env=env, timeout=30):
        return {"tamam": False, "kaynak": str(src), "adimlar": adimlar}
    etiket = _en_yuksek_surum_etiketi(son["cikti"])
    if not etiket:
        return hata("etiket", "kaynak klonda `vX.Y.Z` sürüm etiketi yok; dalın ucuna geçilmez")
    ref = f"refs/tags/{etiket}"
    adimlar[-1] = {"adim": "etiketler", "kod": 0, "cikti": f"seçilen: {etiket}"}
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
    from . import kasa
    upd_ok = adim("update", [*launcher, "update", "--vault", str(root)], cwd=str(root), timeout=600)
    doc_root, doc_launcher, kasa_yeni = root, launcher, None
    if upd_ok:
        t = kasa.yeni_yer(root)  # S-131: eski klasör (işaretiyle) silinmiş olabilir; günlük yeni yeri söyler
        if t:
            doc_root = t
            kasa_yeni = str(doc_root)
            yeni_motor = doc_root / ".bellek" / "motor" / "bin" / "bellek"
            if yeni_motor.is_file():
                doc_launcher = [sys.executable, str(yeni_motor)]
    tamam = upd_ok and adim("doctor", [*doc_launcher, "doctor", "--vault", str(doc_root)],
                            cwd=str(doc_root), timeout=300)
    out = {"tamam": tamam, "kaynak": str(src), "etiket": etiket, "imza": imza, "adimlar": adimlar,
           "uyarilar": uyarilar}
    if tamam and run is subprocess.run and os.environ.get("BELLEK_EXTRA", "").strip() != "0":
        # 0.95.0: sürüm güncellemesinde ek paket kataloğu da kendiliğinden çekilir (en iyi çaba; ağ yoksa önbellek).
        try:
            from . import extra
            from datetime import datetime, timezone
            d = extra.hazirla(doc_root, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), max_yas_saat=0)
            out["katalog"] = "güncellendi" if d.get("tazelendi") else (extra.onbellek_notu(d) or d.get("neden"))
        except Exception:  # noqa: BLE001
            pass
    if kasa_yeni:
        out["kasa_yeni"] = kasa_yeni
    return out


def durum(now: str) -> dict:
    a, st = ayar(), durum_oku()
    yeni, cur = surum_tuple(st.get("en_yeni") or ""), surum_tuple(__version__)
    return {"kontrol": a["kontrol"], "depo": a["depo"], "kurulu": __version__, "en_yeni": st.get("en_yeni"),
            "yeni_var": bool(yeni and cur and yeni > cur), "son_kontrol": st.get("son_kontrol"),
            "hata": st.get("hata") or "", "bildirilen": st.get("bildirilen"), "uydu": bool(st.get("uydu"))}
