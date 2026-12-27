"""`bellek kutu`: cihazlar arası ajan işi, durum, ileti ve onay (S-198)."""

from __future__ import annotations

import json
import shlex
import sys

from . import context as ctx
from .devices import _cihaz_onay

EYLEMLER = ("durum", "kur", "es-ekle", "es-cikar", "izin", "proje", "ver", "iptal", "calis", "servis-kur", "servis-kaldir",
            "ilet", "gelen", "gordu", "bildirildi", "onay-koprusu", "esle-bilgi", "esle-kabul")
_SIMGE = {"bekliyor": "⏳", "alindi": "📥", "suruyor": "▶️", "bitti": "✅", "hata": "❌", "inceleme": "👀", "cakisma": "⚠️"}


def _metin(args) -> str:
    return sys.stdin.read(1024 * 1024 + 1) if args.metin == "-" else (args.metin or "")


def _satirlar(o: dict) -> str:
    out = [f"bu cihaz: {o['bu']['ad']}"]
    for e in o["esler"]:
        gor = "henüz görülmedi" if e["gorulme_sn"] is None else f"son haber {int(e['gorulme_sn'])} sn önce"
        out.append(f"{e['ad']}: {'açık' if e['acik'] else 'kapalı ya da erişilemez'} ({gor})")
    if not o["esler"]:
        out.append("eşleşmiş cihaz yok (`bellek kutu es-ekle`)")
    if o["hata"]:
        out.append(f"UYARI: {o['hata']}")
    for r in o["isler"]:
        out.append(f"{_SIMGE.get(r['durum'], '•')} {r['id']} · {r['yapan_ad']} · {r['ajan']}"
                   f"{' · ' + r['proje'] if r['proje'] else ''} · {r['durum']} · {r['baslik']}")
    return "\n".join(out)


def _izin_metni(v: dict) -> str:
    out = [f"izinli ajanlar: {', '.join(v['ajanlar']) or 'yok'}"]
    out += [f"cihaz {e['ad']} ({c}): {'iş alınır' if e['is_al'] else 'iş alınmaz'}" for c, e in v["esler"].items()]
    out += [f"proje {ad}: {p['yol']} ({'birleştirir' if p['birlestir'] else 'dal gönderir' if p['gonder'] else 'göndermez'})"
            for ad, p in v["projeler"].items()]
    return "\n".join(out)


def _izin_degistir(args, root, now: str) -> int:
    """Güven ve izin GENİŞLETMEK insan onayı ister (PIN); daraltmak istemez."""
    from .. import cihaz, isler, kutu, uyduonay
    v = kutu.izin_oku()
    if args.op == "es-cikar":
        h = isler.hedef_bul(root, args.hedef or "")
        if v["esler"].pop(h["id"], None) is None:
            raise kutu.KutuError("bu cihazla eşleşme yok")
        kutu.izin_yaz(v)
        print("eşleşme kaldırıldı")
        return 0
    if args.op == "es-ekle":
        h = isler.hedef_bul(root, args.hedef or "")
        if h["id"] == cihaz.kimlik()["id"]:
            raise kutu.KutuError("bu cihaz kendisiyle eşleşmez")
        a = " ".join((args.anahtar or "").split()[:2])
        if not uyduonay.ACIK_RE.fullmatch(a):
            raise kutu.KutuError("--anahtar: öteki cihazda `bellek kutu kur` ile yazılan açık anahtar")
        ad = h.get("ad") or h["id"]
        v["esler"][h["id"]] = {"ad": ad, "anahtar": a, "is_al": args.is_al}
        metin = (f"{ad} ({h['id']}) bu cihazla kasa kutusu üzerinden haberleşsin.\nAnahtar: {uyduonay.parmak_izi(a)}\n"
                 + ("Bu cihaz ondan AJAN İŞİ kabul edecek (izinli ajan ve projelerle sınırlı)." if args.is_al
                    else "Bu cihaz ondan iş kabul etmeyecek; yalnız durum ve ileti."))
        komut = f"kutu es-ekle {ad} --anahtar '{a}'" + (" --is-al" if args.is_al else "")
    elif args.op == "izin":
        if args.hedef is None:  # soru, değişiklik değil; kapatmak için açıkça `kapali`
            ctx._out(args, v, _izin_metni(v))
            return 0
        ajanlar = [] if args.hedef == "kapali" else args.hedef.split(",")
        if set(ajanlar) - set(kutu.AJANLAR):
            raise kutu.KutuError(f"ajanlar: {', '.join(kutu.AJANLAR)} (virgülle) ya da kapali")
        daralir = set(ajanlar) <= set(v["ajanlar"])
        v["ajanlar"] = ajanlar
        if daralir:
            kutu.izin_yaz(v)
            print(f"izinli ajanlar: {', '.join(ajanlar) or 'yok'}")
            return 0
        metin = (f"Eşleşmiş cihazlardan gelen işler bu cihazda şu ajanlarla sorulmadan çalışsın: {', '.join(ajanlar)}.\n"
                 "Projesiz iş salt okunur çalışır; yazma yalnız izinli projelerde, ayrı dalda olur.")
        komut = f"kutu izin {args.hedef}"
    else:
        ad = args.hedef or ""
        if args.cikar:
            if v["projeler"].pop(ad, None) is None:
                raise kutu.KutuError("böyle bir proje izni yok")
            kutu.izin_yaz(v)
            print("proje izni kaldırıldı")
            return 0
        p = kutu.proje_dogrula(ad, {"yol": args.yol, "dal": args.dal, "test": shlex.split(args.test or ""),
                                    "uzak": args.uzak, "gonder": args.gonder, "birlestir": args.birlestir})
        v["projeler"][ad] = p
        metin = (f"Eşleşmiş cihazlardan gelen ajan işleri '{ad}' projesinde sorulmadan çalışsın.\nKlasör: {p['yol']}\n"
                 f"Depo: {p['uzak'] or 'klasörün kendi uzak adresi'}\nTest: {shlex.join(p['test']) or 'yok'}\nUzağa: "
                 + (f"test geçince {p['dal']} dalına alınır" if p["birlestir"] else "yalnız iş dalı gönderilir" if p["gonder"]
                    else "hiçbir şey gönderilmez"))
        komut = f"kutu proje {ad} …"
    if not _cihaz_onay(root, now, "bellek — cihazlar arası iş izni", f"{metin}\n\nOnaylıyor musunuz?", komut):
        return 1
    kutu.izin_yaz(v)
    print("kaydedildi")
    return 0


def cmd_kutu(args) -> int:
    from .. import cihaz, isler, kutu, uyduonay
    root, now = ctx.find_vault(args.vault), ctx.utcnow()
    try:
        if args.op == "durum":
            o = kutu.ozet(root)
            ctx._out(args, o, _satirlar(o))
        elif args.op == "kur":
            k = cihaz.kimlik()
            if not k["tanitildi"] or k["misafir"]:
                raise kutu.KutuError("önce bu cihazı tanıtın: `bellek cihaz tanit --ad <ad>`")
            a = kutu.acik_anahtar(olustur=True)
            if a is None:
                raise kutu.KutuError("imza anahtarının açık yarısı okunamadı")
            ad = k.get("ad") or k["id"]
            ctx._out(args, {"anahtar": a, "parmak_izi": uyduonay.parmak_izi(a), "cihaz": k["id"]},
                     f"{a}\n{uyduonay.parmak_izi(a)}\nÖteki cihazda: ./bellek kutu es-ekle {ad} --anahtar '{a}' [--is-al]")
        elif args.op in ("es-ekle", "es-cikar", "izin", "proje"):
            return _izin_degistir(args, root, now)
        elif args.op == "esle-bilgi":
            from .. import esleme
            print(json.dumps(esleme.bilgi(root), ensure_ascii=False))
        elif args.op == "esle-kabul":  # izni açan bu komut değil, paketteki imzalardır (S-200)
            from .. import esleme
            print(json.dumps(esleme.kabul(root, json.loads(sys.stdin.read(256 * 1024))), ensure_ascii=False))
        elif args.op == "ver":
            j = kutu.ver(root, args.hedef or "", args.baslik or "", _metin(args), args.ajan or "", args.proje or "",
                         sure=args.sure, devam=args.devam or "", anahtar=args.anahtar or "")
            ctx._out(args, j, f"iş kutuya kondu: {j['id']}")
        elif args.op == "iptal":
            kutu.iptal(root, args.hedef or "")
            print("iptal istendi")
        elif args.op == "calis":
            from .. import kutu_is
            from ..hosts import devir
            kutu_is.devir = devir
            return kutu.servis_calistir(root)
        elif args.op == "servis-kur":
            if kutu.acik_anahtar() is None:
                raise kutu.KutuError("önce `bellek kutu kur`")
            print(f"servis çalışıyor: {kutu.servis_kur(root)}")
        elif args.op == "servis-kaldir":
            print("servis kaldırıldı" if kutu.servis_kaldir() else "servis kurulu değildi")
        elif args.op == "ilet":
            kutu.ilet(root, args.hedef or "", args.anahtar or "", json.loads(_metin(args)))
            print("kutuya kondu")
        elif args.op == "gelen":
            print(json.dumps(kutu.gelenler(root), ensure_ascii=False))
        elif args.op == "gordu":
            kutu.gordu(root, args.hedef or "", args.anahtar or "")
        elif args.op == "bildirildi":
            kutu.bildirildi(root, args.hedef or "", args.durum or "")
        else:
            def yaz(m: dict) -> None:
                sys.stdout.write(json.dumps(m, ensure_ascii=True) + "\n")
                sys.stdout.flush()
            return kutu.onay_koprusu(root, args.hedef or "", sys.stdin.fileno(), yaz)
    except (kutu.KutuError, isler.IsError, cihaz.CihazError, ValueError) as e:
        print(f"bellek kutu {args.op}: {e}", file=sys.stderr)
        return 2
    return 0
