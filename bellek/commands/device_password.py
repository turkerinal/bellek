"""Cihaz parolaları (S-210): `bellek cihaz parola-*` ve `bellek yetki calistir … --cihaz`.

Parola ve kurtarma anahtarı yalnız kullanıcının KENDİ terminalinde yazılır ve gösterilir; ajan oturumunda bu işler çalışmaz.
Tek ayrıcalık `parola-uzak`: Telegram botu, kullanıcının yazdığı parolayı standart girdiden verir (S-214, DP-14)."""

from __future__ import annotations

import contextlib
import getpass
import json
import os
import select
import sys
import time
from pathlib import Path

from . import context as ctx


def _kendi_terminali() -> bool:
    from .. import yetki
    return yetki._human_tty() and not ctx._agent_env() and ctx._agent_ancestor() is None


def _gizle() -> None:
    """Bu süreç düz parola tutacak: çekirdek dökümü kapalı, aynı kullanıcının öteki süreçleri belleğini okuyamaz."""
    with contextlib.suppress(Exception):  # Linux dışı ya da kısıtlı ortam: koruma eksik kalır, iş durmaz
        import ctypes
        import resource
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE


# Yalnız Debian minimal kurulan cihazda root parolası verildiyse `sudo` kurulu değildir.
IPUCU = {"sudo-yok": "Cihazda root olarak (`su -`) kurun. Debian/Ubuntu: `apt install sudo`, sonra `adduser {hesap} sudo`",
         "sudo-yetki": "Cihazda root olarak (`su -`) verin. Debian/Ubuntu: `adduser {hesap} sudo`, Arch/Fedora: `usermod -aG wheel {hesap}`"}


DAR = ["dene", "gunluk-hata"]       # yalnız okuyan işlemler: Telegram'dan eklenen yeni kaydın kapsamı
KARAR_SN = 180                      # `parola-uzak`: "kaydet" bu sürede gelmezse mühür atılır


def _ileti(r: dict, hedef: str) -> str:
    ek = IPUCU.get(r["durum"], "").format(hesap=hedef.split("@", 1)[0])
    return ". ".join(x for x in (r["ileti"], ek) if x)


def _kasa_sor(eski: dict | None) -> bool:
    """Kasa seçilir; masaüstü kasası yoksa farkı kullanıcı onaylar (kayıt zaten root deposundaysa yeniden sorulmaz)."""
    from .. import anahtarkasa
    if anahtarkasa.sec().ad != anahtarkasa.Sistem.ad or (eski or {}).get("kasa") == anahtarkasa.Sistem.ad:
        return True
    return _evet("Bu oturumda KWallet ya da Secret Service yok. Mühürlü kayıt yalnız root'un okuyabildiği bir dosyada duracak. "
                 "Disk şifreli değilse diski eline geçiren biri parolayı açabilir. Devam edilsin mi?")


def _evet(soru: str) -> bool:
    try:
        return input(soru + " [evet/hayır]: ").strip().lower() in ("evet", "e", "yes", "y")
    except EOFError:
        return False


def cmd(args, root: Path, now: str, onay) -> int:
    from .. import anahtarkasa, cihazparola
    from ..kutu import KutuError
    try:
        return {"parola": _menu, "parola-hedef": _hedef, "parola-uzak": _uzak, "parola-durum": _durum, "parola-ekle": _ekle,
                "parola-sil": _kaldir, "parola-iptal": _kaldir, "parola-yedek": _yedek, "parola-geri": _geri}[args.op](args, root, now, onay)
    except (cihazparola.ParolaHata, anahtarkasa.KasaHata, KutuError) as e:
        print(f"bellek cihaz {args.op}: {e}" + (ANAHTAR_KALDI if getattr(args, "anahtar", False) else ""), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\n" + ("KESİLDİ: kayıt değişmiş, önceki parola iptal edilmiş olabilir. `./bellek cihaz parola-durum` ile bakın"
                      if getattr(args, "yaziyor", False) else "vazgeçildi; hiçbir şey kaydedilmedi")
              + (ANAHTAR_KALDI if getattr(args, "anahtar", False) else ""), file=sys.stderr)
        return 130


def _terminal_ister(args) -> None:
    from ..cihazparola import ParolaHata
    if not _kendi_terminali():
        raise ParolaHata("yalnız kullanıcının kendi terminalinde çalışır; parolayı ya da kurtarma anahtarını sohbete yazmayın. "
                         f"Kullanıcı: ./bellek cihaz {args.op}{' ' + args.deger if args.deger else ''}")


def _yedek_satiri(acik: str) -> str:
    from .. import cihazparola as cp
    try:
        return f"açık · kurtarma anahtarı parmak izi {cp.yedek_izi(acik)}"
    except cp.ParolaHata as e:
        return f"BOZUK · {e}"


def _durum(args, root: Path, now: str, onay) -> int:
    from .. import anahtarkasa, cihazaraci, cihazparola, duzey
    cp_goster = cihazparola.goster
    v = cihazparola.liste()
    try:
        k = anahtarkasa.sec()
        kasa = k.ad + (f" ({k.aciklama})" if k.aciklama else "")
    except anahtarkasa.KasaHata as e:
        kasa = f"YOK ({e})"
    a, gecerli = cihazparola.araci_durumu(), None
    if a != "yok":
        with contextlib.suppress(cihazparola.ParolaHata):
            gecerli = cihazparola.bagli()
    satir = [f"parola aracısı: {a}" + ("" if a == "guncel" else f" → {cihazparola.kur_yonergesi()}"), f"anahtar kasası: {kasa}",
             "yedek: " + (_yedek_satiri(v["yedek"]) if v["yedek"] else "kapalı")]
    for ad, k in sorted(v["cihazlar"].items()):
        e = k.get("eylemler")
        satir.append(f"- {ad} · {cp_goster(k.get('hedef'))} · {cp_goster(k.get('zaman'))[:10]} · işlemler: "
                     + ("hepsi" if not e else cp_goster(", ".join(map(str, e)) if isinstance(e, list) else e))
                     + (" · yedekte" if k.get("yedek") else "") + (" · PAROLA REDDEDİLDİ, yenileyin" if k.get("red") else ""))
        if gecerli is not None and ad not in gecerli:
            satir[-1] += " · ARACIDA GEÇERLİ DEĞİL, çalışmaz"
    for ad in sorted(set(gecerli or ()) - set(v["cihazlar"])):
        satir.append(f"- {ad} · LİSTEDE YOK ama aracıda GEÇERLİ: kopyası çalışabilir. Gereksizse `./bellek cihaz parola-iptal {ad}`")
    if a != "yok" and gecerli is None:
        satir.append("DİKKAT: aracıdaki geçerli kayıtlar okunamadı; yukarıdaki liste eksik ya da değiştirilmiş olabilir")
    if not v["cihazlar"]:
        satir.append("kayıtlı cihaz parolası yok (`./bellek cihaz parola-ekle <ad> --hedef kullanıcı@adres`)")
    satir.append("işlemler (`./bellek yetki calistir <işlem> --cihaz <ad> --neden \"…\"`):")
    satir += [f"  {x:<22} {duzey.ADLAR[e['duzey']]:<12} {e['aciklama']}" for x, e in cihazaraci.UZAK.items()]
    ctx._out(args, {"araci": a, "kasa": kasa, "yedek": bool(v["yedek"]), "cihazlar": v["cihazlar"], "gecerli": None if gecerli is None else sorted(gecerli),
                    "islemler": {x: e["duzey"] for x, e in cihazaraci.UZAK.items()}}, "\n".join(satir))
    return 0


def _yaz(soru: str) -> str:
    try:
        return input(soru).strip()
    except EOFError:
        return ""


def _islemler(istenen: list[str] | None, eski: dict | None) -> list[str] | None:
    """İzinli işlemler (None: hepsi). Yenilemede `--islem` yoksa kayıttaki daraltma korunur; genişletmek `--islem hepsi` ister."""
    from .. import cihazaraci
    from ..cihazparola import ParolaHata
    if istenen == ["hepsi"]:
        return None
    e = istenen or (eski or {}).get("eylemler")
    if e is None:
        return None
    if not isinstance(e, list) or not e or not all(isinstance(x, str) and x in cihazaraci.UZAK for x in e):
        raise ParolaHata(f"işlem listesi geçersiz; --islem ile yazın: {', '.join(cihazaraci.UZAK)} (ya da tek başına `hepsi`)")
    return sorted(set(e))


def _ekle(args, root: Path, now: str, onay) -> int:
    from .. import cihazkur, cihazparola as cp, uyduonay
    _terminal_ister(args)
    ad = cp.ad_coz(root, args.deger)
    if cp.araci_durumu() != "guncel":
        raise cp.ParolaHata(cp.kur_yonergesi())
    v = cp.liste()
    adlar = cp.baglar(root, ad)
    eski = v["cihazlar"].get(ad) or next((v["cihazlar"][a] for a in adlar if a in v["cihazlar"]), None)  # adı değişmişse eski adıyla
    islem = _islemler(args.islem, eski)
    hedef, port = args.hedef, args.port
    if not hedef:
        # Kayıttaki adres gösterilip onaylatılmaz: listeyi değiştiren bir süreç yeni parolayı kendi makinesine göndertebilirdi.
        hedef = _yaz(f"{ad} cihazındaki hesabı kendiniz yazın (kullanıcı@adres): ")
    adres = cp.hedef_coz(hedef, port)[1]
    ayni = bool(eski) and (eski.get("hedef"), eski.get("port")) == (hedef, port)
    if eski and not ayni:
        print(f"DİKKAT: yazdığınız hedef yerel kayıttakinden FARKLI (kayıtta: {cp.goster(eski.get('hedef'))}, kapı {cp.goster(eski.get('port'))}). Cihazın adresini siz "
              "değiştirmediyseniz durun. Kapı 22 değilse `--port` ile yazın.")
    host, tanidik = cihazkur.host_anahtari(adres, port)
    onceki = eski.get("host") if ayni else None
    print(f"Cihaz: {ad}\nHesap: {hedef} (kapı {port})\nCihazın SSH kimliği: {uyduonay.parmak_izi(host)}"
          + (" — KAYITTAKİNDEN FARKLI: cihaz yeniden kurulmadıysa durun" if onceki and onceki != host else
             " (yerel kayıttakiyle aynı)" if onceki else " (daha önce tanınmış)" if tanidik else " (İLK KEZ görülüyor: cihazda `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` ile karşılaştırın)")
          + f"\nİzinli işlemler: {', '.join(islem) if islem else 'HEPSİ (kapatma ve yeniden başlatma dahil)'}"
          + f"\nŞifreli yedek: {'açık' if v['yedek'] else 'kapalı, parola yalnız bu bilgisayarda mühürlenir'}")
    if dusen := [a for a in adlar if a != ad]:
        print(f"Aynı cihazın eski adla kayıtlı parolası iptal edilecek: {', '.join(dusen)}")
    if cp.kasa_kimligi(root, ad):
        print("Bu cihaz bellek'le eşleşmiş: ajan orada bellek'in kurulu olduğu hesaba girebilir ve o hesapta yazılan parolayı "
              "yakalayabilir. Bu iş için cihazda ayrı bir sudo hesabı kullanın (docs/device-passwords.tr.md).")
    if not _evet("Parola yalnız bu hesaba, bu kimlikteki cihaza, bu işlemler için gönderilecek. Doğru mu?"):
        print("vazgeçildi; hiçbir şey kaydedilmedi")
        return 1
    if not _kasa_sor(eski):  # parolayı sormadan önce
        print("vazgeçildi; hiçbir şey kaydedilmedi")
        return 1
    if v["yedek"] and not _evet(f"Yedek açık. Kurtarma anahtarınızın parmak izi {cp.yedek_izi(v['yedek'])}; "
                                "sakladığınız notla aynı mı?"):
        raise cp.ParolaHata("parmak izi tutmuyor: yedeği `./bellek cihaz parola-yedek kapat` ile kapatıp yeniden açın")
    _gizle()
    h = _denenmis(args, root, now, ad, hedef, port, host, islem, v["yedek"])
    if h is None:
        return 1
    print("Deneme geçti: bağlantı ve yönetici yetkisi TAMAM. Henüz hiçbir şey kaydedilmedi." + (" Kaydedince önceki parola iptal edilir." if adlar else ""))
    if _sec("  1) Kaydet\n  2) Vazgeç\nSeçim: ", 2) != 1:
        print("vazgeçildi; hiçbir şey kaydedilmedi" + (", önceki kayıt geçerli" if adlar else "") + (ANAHTAR_KALDI if getattr(args, "anahtar", False) else ""))
        return 1
    args.yaziyor = True
    yedek_eksik = 0
    try:
        cp.kaydet(root, now, h)
    except cp.YedekHata as e:
        yedek_eksik = 1
        print(f"DİKKAT: {e}. Yedek için sonra parolayı yeniden ekleyin", file=sys.stderr)
    print(f"{ad} hazır. Ajan işlemleri şöyle ister: ./bellek yetki calistir <işlem> --cihaz {ad} --neden \"…\"")
    return yedek_eksik


ANAHTAR_KALDI = ("\nCihaza eklenen SSH anahtarı duruyor. İstemiyorsanız cihazda ~/.ssh/authorized_keys içindeki "
                 "`bellek-cihaz-araci` satırını silin.")


def _denenmis(args, root: Path, now: str, ad: str, hedef: str, port: int, host: str, islem: list[str] | None, yedek: str | None) -> dict | None:
    """Parolayı sorar ve kaydetmeden dener. Yanlışsa bir kez daha sorar; sınırı asıl tutan aracıdır. None: geçmedi."""
    from .. import cihazparola as cp
    for hak in (1, 0):
        parola = getpass.getpass(f"{hedef} hesabının sudo parolası (görünmez): ")
        if parola != getpass.getpass("Yeniden: "):
            raise cp.ParolaHata("iki yazım aynı değil; hiçbir şey kaydedilmedi")
        h = cp.hazirla(root, now, ad, hedef, port, host, parola, islem, yedek=yedek)
        print("Deneniyor…")
        r = _anahtarli_dene(args, h, hedef, port, host, parola, lambda: _evet(
            "Aracının SSH anahtarı cihazda yok. Şimdi eklensin mi? (Gerekirse az önce yazdığınız parolayla girilir)"))
        del parola
        if r["tamam"]:
            if r["ileti"]:
                print(f"DİKKAT: {r['ileti']}")
            return h
        print(f"Deneme geçmedi, KAYDEDİLMEDİ: {_ileti(r, hedef) or 'bilinmeyen hata'}" + (ANAHTAR_KALDI if getattr(args, "anahtar", False) else ""), file=sys.stderr)
        if r["durum"] != "parola-red" or not hak:
            return None
        print("Parolayı bir kez daha yazabilirsiniz (Ctrl-C: vazgeç).")
    return None


def _anahtarli_dene(args, h: dict, hedef: str, port: int, host: str, parola: str, izin) -> dict:
    """Aracının SSH anahtarı cihazda yoksa `izin()` ile ekler ve yeniden dener. `args.anahtar`: cihazda anahtar kaldı."""
    from .. import cihazparola as cp
    r = cp.dene(h)
    if r["durum"] == "ssh-izin" and izin():
        if cp.anahtar_ekle_parolayla(hedef, port, host, parola):
            args.anahtar = True  # denemeden önce: yarıda kesilirse de söylensin
            return cp.dene(h)
        r["ileti"] = "aracının SSH anahtarı cihaza eklenemedi: parola yanlış ya da cihaz SSH'de parolayla girişe kapalı"
    return r


def _sec(soru: str, azami: int) -> int | None:
    y = _yaz(soru)
    return int(y) if y.isascii() and y.isdigit() and int(y) <= azami else None


def _menu(args, root: Path, now: str, onay) -> int:
    """`bellek cihaz parola`: numaralı menü. Seçimler kullanıcının terminalinde yapılır; işi `_ekle` ve `_kaldir` görür."""
    from .. import cihazparola as cp
    _terminal_ister(args)
    if cp.araci_durumu() != "guncel":
        raise cp.ParolaHata(cp.kur_yonergesi())
    a = cp.adaylar(root)
    if args.deger:
        ad = cp.ad_coz(root, args.deger)
    else:
        print("Cihaz parolaları")
        for i, x in enumerate(a, 1):
            k = x["kayit"]
            print(f"  {i}) {x['ad']:<20} " + ("kayıt yok" if not k else "PAROLA REDDEDİLDİ, yenileyin" if k.get("red") else
                                               f"kayıtlı, {cp.goster(k.get('zaman'))[:10]}"))
        print(f"  {len(a) + 1}) başka cihaz\n  0) çıkış")
        n = _sec("Seçim: ", len(a) + 1)
        if not n:
            print("çıkıldı; hiçbir şey değişmedi")
            return 0 if n == 0 else 1
        ad = a[n - 1]["ad"] if n <= len(a) else cp.ad_coz(root, _yaz("Cihaza vereceğiniz ad: "))
    kayitli = ad in cp.liste()["cihazlar"] or ad in cp.bagli()
    print(f"\n{ad}\n  1) {'Parolayı yenile' if kayitli else 'Parola ekle'}" + ("\n  2) Parolayı iptal et" if kayitli else "") + "\n  0) çıkış")
    n = _sec("Seçim: ", 2 if kayitli else 1)
    if not n:
        print("çıkıldı; hiçbir şey değişmedi")
        return 0 if n == 0 else 1
    args.deger = ad
    if n == 2:
        if not _evet(f"{ad} parolası kalıcı iptal edilsin mi? Geri alınamaz."):
            print("vazgeçildi; hiçbir şey değişmedi")
            return 1
        args.op = "parola-iptal"
        return _kaldir(args, root, now, onay)
    kapi = _yaz("SSH kapısı [22]: ") or "22"
    if not (kapi.isascii() and kapi.isdigit()):
        raise cp.ParolaHata("kapı bir sayı olmalı")
    args.op, args.port = "parola-ekle", int(kapi)
    if not args.islem and not kayitli:
        n = _sec("Ajan bu cihazda ne yapabilsin?\n  1) Yalnız okusun (sistem hataları)\n  2) Bakım da yapsın (önbellek temizliği, servis yeniden "
                 "başlatma, Debian'da resmi depodan paket kurma ve yetim paket temizliği; onayınızla)\n  3) Hepsi (güncelleme, yeniden başlatma, kapatma; her seferinde PIN'le)\nSeçim: ", 3)
        if not n:
            print("vazgeçildi; hiçbir şey kaydedilmedi")
            return 1
        args.islem = [DAR, [*DAR, "servis-yeniden-baslat", "apt-temizle", "pacman-temizle", "apt-kur", "apt-yetim"], ["hepsi"]][n - 1]
    return _ekle(args, root, now, onay)


# ---------------------------------------------------------------- Telegram botu


def _bot_ister() -> None:
    """Kaza koruması: ajan oturumu bu yolu kullanmasın. Ortamını ve ata zincirini gizleyen süreci durdurmaz; o da yalnız kendi
    bildiği parolayı kaydedebilir (DP-11), hiçbir parolayı okuyamaz."""
    from ..cihazparola import ParolaHata
    if ctx._agent_env() or ctx._agent_ancestor() is not None or ctx._agent_env_ancestor():
        raise ParolaHata("bu komut yalnız Telegram botunundur; ajan oturumunda çalışmaz")


def _hedef(args, root: Path, now: str, onay) -> int:
    """Parola sorulmadan önce gösterilecekler. Adsız: menüdeki cihazlar. Adla: hesap, SSH kimliği, kapsam (JSON)."""
    from .. import anahtarkasa, cihazkur, cihazparola as cp, uyduonay
    _bot_ister()  # `parola-uzak` reddedecekse kullanıcı parolayı boşuna yazmasın
    if cp.araci_durumu() != "guncel":
        raise cp.ParolaHata(cp.kur_yonergesi())
    if not args.deger:
        print(json.dumps({"cihazlar": [{"ad": x["ad"], "kayitli": bool(x["kayit"]), "red": bool((x["kayit"] or {}).get("red"))}
                                       for x in cp.adaylar(root)]}, ensure_ascii=False))
        return 0
    ad = cp.ad_coz(root, args.deger)
    adlar = cp.baglar(root, ad)
    v = cp.liste()["cihazlar"]
    eski = v.get(ad) or next((v[a] for a in adlar if a in v), None) or {}
    hedef, port = args.hedef or eski.get("hedef"), args.port if args.hedef else eski.get("port", 22)
    if not hedef:
        print(json.dumps({"ad": ad, "hedef": None}, ensure_ascii=False))
        return 0
    if not isinstance(hedef, str) or type(port) is not int:
        raise cp.ParolaHata("yerel kayıt bozuk; `./bellek cihaz parola` ile terminalde yenileyin")
    adres = cp.hedef_coz(hedef, port)[1]
    kasa = anahtarkasa.sec()
    kasa.hazirla(ad)
    host, tanidik = cihazkur.host_anahtari(adres, port)
    izinli = cp.kapsam()  # yerel listeden değil: ajan orada genişletebilirdi
    islem = _islemler(None, {"eylemler": izinli[adlar[0]]}) if adlar and adlar[0] in izinli else DAR
    print(json.dumps({"ad": ad, "hedef": hedef, "port": port, "host": host, "parmak": uyduonay.parmak_izi(host), "tanidik": tanidik,
                      "degisti": bool(eski.get("host")) and (eski.get("hedef"), eski.get("port")) == (hedef, port) and eski["host"] != host,
                      "eylemler": islem, "kayitli": bool(adlar), "dosyada": kasa.ad == anahtarkasa.Sistem.ad,
                      "yedek": bool(cp.liste()["yedek"])}, ensure_ascii=False))
    return 0


def _satir(sure: float, azami: int = 8192, fd: int = 0) -> str | None:
    """Standart girdiden bir satır; süre dolarsa ya da girdi kapanırsa None. Ara bellek kullanmaz: parola orada kalmasın."""
    son, b = time.monotonic() + sure, b""
    while not b.endswith(b"\n"):
        kalan = son - time.monotonic()
        if kalan <= 0 or len(b) > azami or not select.select([fd], [], [], kalan)[0]:
            return None
        p = os.read(fd, 1)
        if not p:
            return None
        b += p
    return b.decode("utf-8", "replace").strip("\r\n")


def _uzak(args, root: Path, now: str, onay) -> int:
    """Bot için tek süreçlik akış: girdi satırı (JSON) → deneme → yanıt satırı → "kaydet" → yanıt satırı. Mühür yalnız bu sürecin
    belleğindedir; "kaydet" gelmezse süreçle birlikte gider. Yedek alınmaz: parmak izi onayı terminal ister."""
    from .. import anahtarkasa, cihazparola as cp
    from ..kutu import KutuError

    def de(**k) -> None:
        print(json.dumps(k, ensure_ascii=False), flush=True)
    try:
        _bot_ister()
        if sys.stdin.isatty():
            raise cp.ParolaHata("bu komut Telegram botunundur; terminalde `./bellek cihaz parola` kullanın")
        _gizle()
        try:
            i = json.loads(_satir(30) or "")
            alan = [i[k] for k in ("ad", "hedef", "host", "parola")]
            port, islem = i["port"], i["eylemler"]
        except (ValueError, KeyError, TypeError):
            raise cp.ParolaHata("istek eksik ya da bozuk") from None
        if not all(isinstance(x, str) for x in alan) or type(port) is not int or not (islem is None or isinstance(islem, list) and islem):
            raise cp.ParolaHata("istek eksik ya da bozuk")
        ad, hedef, host, parola = alan
        del i, alan
        if cp.araci_durumu() != "guncel":
            raise cp.ParolaHata(cp.kur_yonergesi())
        ad = cp.ad_coz(root, ad)
        h = cp.hazirla(root, now, ad, hedef, port, host, parola, islem, yedek=False)
        r = _anahtarli_dene(args, h, hedef, port, host, parola, lambda: True)
        del parola
        de(tamam=r["tamam"], durum=r["durum"], ileti=_ileti(r, hedef), anahtar=getattr(args, "anahtar", False))
        if not r["tamam"]:
            return 1
        if _satir(KARAR_SN) != "kaydet":
            de(tamam=False, durum="vazgecildi", ileti="hiçbir şey kaydedilmedi")
            return 1
        cp.kaydet(root, now, h)
        de(tamam=True, durum="kaydedildi", ileti="")
        return 0
    except (cp.ParolaHata, anahtarkasa.KasaHata, KutuError) as e:
        de(tamam=False, durum="hata", ileti=cp.goster(e), anahtar=getattr(args, "anahtar", False))
        return 2


def _kaldir(args, root: Path, now: str, onay) -> int:
    from .. import cihazaraci, cihazparola as cp
    iptal, ad = args.op == "parola-iptal", args.deger or ""
    if not cihazaraci.AD_RE.fullmatch(ad):  # onay metnine denetlenmemiş ad girmez
        raise cp.ParolaHata("cihaz adı geçersiz")
    listede = ad in cp.liste()["cihazlar"]
    if not _kendi_terminali() and not onay(root, now, "bellek — cihaz parolasını kaldırma",
                                           f"{ad} cihazının saklı parolası " + ("İPTAL edilsin mi? Eski kopyaları da çalışmaz, geri alınamaz."
                                                                                if iptal else "silinsin mi? Yeniden eklemek parolayı yazmanızı ister."),
                                           f"cihaz {args.op} {ad}"):
        return 1
    args.yaziyor = True
    r = cp.kaldir(root, now, ad, iptal)
    kalan = (f"İptal YAZILDI, kopyalar çalışmaz. Kalan kaydı `./bellek cihaz parola-sil {ad}` kaldırır." if r["iptal"]
             else "Aynı komutu yeniden çalıştırın.")
    ctx._out(args, {**r, "listede": listede}, (f"{ad}: parola iptal edildi" + _gecerli_kalan() if iptal else
                       f"{ad}: parola silindi" if listede else
                       f"{ad}: listede kaydı yoktu; bu bilgisayardaki anahtar kasalarında ya da yedekte kalmışsa kaldırıldı") if not r["eksik"] else (
                       f"{ad}: TAMAMLANMADI\n" + "\n".join(f"- {x}" for x in r["eksik"]) + "\n" + kalan)
             + ("\nParolanın sızdığını düşünüyorsanız cihazda `passwd` ile değiştirin: iptal yalnız buradaki kaydı öldürür." if iptal else ""))
    return 1 if r["eksik"] else 0


def _gecerli_kalan() -> str:
    """İptal yalnız yazılan adı öldürür; aynı parola başka adla da kayıtlı olabilir (ad değişmiş ya da sahte kayıt konmuş)."""
    from .. import cihazparola as cp
    try:
        k = sorted(cp.bagli())
    except cp.ParolaHata as e:
        return f"\nDİKKAT: başka geçerli kayıt kaldı mı bilinmiyor ({e})"
    return f"\nAracıda HÂLÂ geçerli olanlar: {', '.join(k)}" if k else "\nAracıda geçerli başka kayıt yok."


def _yedek(args, root: Path, now: str, onay) -> int:
    from .. import cihazparola as cp, sifre
    if args.deger == "ac":
        _terminal_ister(args)
        _gizle()
        metin, acik = cp.yedek_ac(root, now)
        print("Kurtarma anahtarınız (YALNIZ ŞİMDİ gösterilir, hiçbir yere yazılmaz):\n\n  " + metin
              + f"\n\nParmak izi: {sifre.parmak_izi(sifre.b64c(acik))}\n"
              "İkisini kâğıda ya da parola yöneticinize yazın. Kasaya, bir depoya ya da sohbete koymayın. Kaybolursa yedek açılamaz.")
        if input("Yazdıysanız anahtarın son dört karakterini girin: ").strip().upper() != metin[-4:]:
            raise cp.ParolaHata("eşleşmedi; yedek açılmadı ve gösterilen anahtar geçersiz")
        cp.yedek_sabitle(acik)
        eski = sorted(cp.liste()["cihazlar"])
        print("yedek açık: bundan sonra eklenen parolalar şifreli olarak özel kasaya da yazılır."
              + (f"\nŞunlar henüz yedekte değil (yedek parola yazılırken alınır; yeniden ekleyin): {', '.join(eski)}" if eski else ""))
        return 0
    if args.deger == "kapat":
        if not _kendi_terminali() and not onay(root, now, "bellek — parola yedeğini kapatma",
                                               "Şifreli parola yedekleri kasadan kaldırılsın mı? Git geçmişindeki şifreli kopyalar kalır.",
                                               "cihaz parola-yedek kapat"):
            return 1
        n = cp.yedek_kapat(root, now)
        print(f"yedek kapatıldı; {n} şifreli dosya kasadan kaldırıldı (git geçmişinde şifreli kopya kalır)")
        return 0
    if args.deger:
        raise cp.ParolaHata("kullanım: ./bellek cihaz parola-yedek [ac|kapat]")
    y = [{a: cp.goster(x.get(a)) for a in ("ad", "zaman", "anahtar")} for x in cp.yedekler(root)]
    ctx._out(args, {"acik": bool(cp.liste()["yedek"]), "yedekler": y},
             "\n".join([f"yedek: {'açık' if cp.liste()['yedek'] else 'kapalı'}", *(f"- {x['ad']} · {str(x['zaman'])[:10]} · anahtar {x['anahtar']}" for x in y)]))
    return 0


def _geri(args, root: Path, now: str, onay) -> int:
    from .. import cihazparola as cp
    _terminal_ister(args)
    if cp.araci_durumu() != "guncel":
        raise cp.ParolaHata(cp.kur_yonergesi())
    if not cp.yedekler(root):
        raise cp.ParolaHata("kasada parola yedeği yok")
    if not _kasa_sor(None):
        print("vazgeçildi; hiçbir şey geri konmadı")
        return 1
    _gizle()
    gizli = cp.kurtarma_coz(getpass.getpass("Kurtarma anahtarı (görünmez): "))
    args.yaziyor = True
    r = cp.geri(root, now, gizli, args.deger)
    print((f"geri kondu: {', '.join(r['konan'])}" if r["konan"] else "geri konan yok")
          + (f"\nbu anahtarla açılmadı: {', '.join(r['acilmayan'])}" if r["acilmayan"] else "")
          + (f"\niptal edilmiş, geri konmadı: {', '.join(r['iptal'])}" if r["iptal"] else "")
          + "".join(f"\n{a} geri konmadı: {x}" for a, x in r["atlanan"].items()))
    neden = "yedekten dönen parolanın çalıştığı denetleniyor"
    for ad in r["konan"]:
        hedef, port, host, eylemler = r["hedefler"][ad]  # mührün içinden: liste bu arada değişmiş olabilir
        print(f"{ad}: izinli işlemler: {', '.join(eylemler) if eylemler else 'HEPSİ (kapatma ve yeniden başlatma dahil)'}")
        d = cp.calistir(root, now, ad, "dene", [], neden)
        if d["durum"] == "ssh-izin" and _anahtar_onayi(ad, hedef, port, host) and cp.anahtar_ekle(hedef, port, host):
            d = cp.calistir(root, now, ad, "dene", [], neden)
        print(f"{ad}: " + ("çalışıyor" if d["durum"] == "tamam" and d["rc"] == 0 else _ileti(d, hedef)))
    return 0 if r["konan"] else 1


def _anahtar_onayi(ad: str, hedef: str, port: int, host: str) -> bool:
    """`ssh` birazdan giriş parolasını sorabilir. Yedek dosyasını kasaya yazabilen herkes koyabilir (kurtarma anahtarının açık
    yarısı gizli değildir): bu yüzden hedefi kullanıcı yazar, kapıyı ve SSH kimliğini görür."""
    from .. import uyduonay
    print(f"{ad}: bu makinenin aracı anahtarı cihazda yok. Yedekteki kapı {port}, SSH kimliği {uyduonay.parmak_izi(host)}\n"
          "(cihazda `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub` ile karşılaştırın)")
    if _yaz("Anahtarı eklemek için hesabı kendiniz yazın (kullanıcı@adres; boş: atla): ") != hedef:
        print(f"yazılan hesap yedektekiyle aynı değil (yedekte: {hedef}); anahtar eklenmedi")
        return False
    return _evet(f"Anahtar {hedef} hesabına, kapı {port}, bu SSH kimliğindeki cihaza eklensin mi? (ssh giriş parolanızı sorabilir)")


def cihaz_cikti(root: Path, now: str, r: dict) -> tuple[str, dict]:
    """Cihaz kasadan çıkarılınca (`cihaz cikar`, `cihaz kur --geri-al`) parolası da iptal edilir; onay çıkarma onayıdır.
    Dönüş: (ileti, `--json` için aynı bilgi). `iptal`: iptal edilen adlar; `tamam`: yapılamayan iş kalmadı."""
    from .. import cihazparola as cp
    s = cp.cihaz_iptal(root, now, r["id"], r.get("ad") or r["id"]) or {"adlar": [], "eksik": [], "supheli": []}
    t = {"tamam": not s["eksik"], "iptal": s["adlar"], "supheli": s["supheli"], "eksik": s["eksik"]}
    supheli = (f"\nBu cihaza bağlı olmayan ama onun olabilecek saklı parolalar: {', '.join(s['supheli'])}. Biri bu cihazınsa: "
               "./bellek cihaz parola-iptal <ad>" if s["supheli"] else "")
    if t["tamam"]:
        return ("\nSaklı parolası da iptal edildi." if s["adlar"] else "") + supheli, t
    if s["adlar"]:
        return (f"\nSaklı parolası iptal edildi ama temizlik bitmedi ({'; '.join(s['eksik'])}): "
                + ", ".join(f"./bellek cihaz parola-sil {a}" for a in s["adlar"]) + supheli), t
    return (f"\nSaklı parola iptali TAMAMLANMADI ({'; '.join(s['eksik'])}). Parolayı geçerli sayın; yeniden deneyin: "
            f"./bellek cihaz cikar {r['id']}"), t


def calistir(args, root: Path | None) -> int:
    """`bellek yetki calistir <işlem> [birim | paket …] --cihaz <ad> --neden "…"`."""
    from .. import anahtarkasa, cihazparola as cp
    try:
        r = cp.calistir(root, ctx.utcnow(), args.cihaz, args.eylem[0], args.eylem[1:], args.neden)
    except (cp.ParolaHata, anahtarkasa.KasaHata) as e:
        print(f"bellek yetki: {e}", file=sys.stderr)
        return 2
    if getattr(args, "json", False):
        ctx._out(args, r)
    else:
        if r["cikti"]:
            print(r["cikti"].rstrip())
        if r["ileti"]:
            hedef = cp.goster((cp.liste()["cihazlar"].get(args.cihaz) or {}).get("hedef") or "hesap")
            print(f"bellek yetki: {args.cihaz}: {_ileti(r, hedef)}", file=sys.stderr)
    return r["rc"] if r["durum"] == "tamam" and isinstance(r["rc"], int) else 2
