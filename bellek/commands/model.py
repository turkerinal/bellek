"""`bellek model`: işin kademesine göre model tablosu, tarama ve öneriler (S-208)."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

from . import context as ctx

LISTE_SATIR = 15  # grup başına
_DURUM = {"giris": "giriş gerekli", "hata": "yanıt vermedi", "yok": "kurulu değil"}


def cmd_model(args) -> int:
    from .. import locking
    from ..hosts import model_secim as ms
    root, now = ctx.find_vault(args.vault), ctx.utcnow()
    p = args.arg
    try:
        if args.op == "tara" and args.oto:
            ms.tara(root, now)
            return 0
        if args.op == "tara" or args.op != "geri" and not ms.envanter().get("araclar"):
            if not args.json:
                print("araçlar taranıyor (model çağrılmaz)…", file=sys.stderr)
            ms.tara(root, now)
        if args.op == "durum" and p:
            raise ms.SecimHatasi(f"bilinmeyen işlem: {p[0]} (yardım: `bellek model --help`)")
        if args.op in ("durum", "tara"):
            d = ms.durum(root, now)
            if args.op == "tara":
                d = {**d, "ok": True, "metin": f"tarandı: {_arac_ozeti(d)}"}
            ctx._out(args, d, _metin(d))
            return 0
        if args.op == "liste":
            kademe = args.kademe or (p[0] if p else None)
            if kademe and kademe not in ms.KADEMELER:
                raise ms.SecimHatasi(f"kademe: {', '.join(ms.KADEMELER)}")
            m = ms.liste(root, now, kademe)
            ctx._out(args, {"modeller": m}, _liste_metni(m) or "model bulunamadı (`bellek model tara`)")
            return 0
        if args.op == "coz":
            zincir, notlar = ms.coz(_gerekli(p, 1, "bellek model coz <kademe>")[0], root, now)
            ctx._out(args, {"kademe": p[0], "zincir": zincir, "notlar": notlar},
                     "\n".join([h["ref"] for h in zincir] + notlar) or "kullanılabilir model yok")
            return 0
        if args.op == "sec":
            k, *model = _gerekli(p, 2, "bellek model sec <hafif|orta|guclu> <model>[,<yedek>…]")
            satirlar = [ms.sec(k, ",".join(model), now)]
        elif args.op in ("onayla", "reddet"):
            fn = ms.onayla if args.op == "onayla" else ms.reddet
            satirlar = fn(root, _gerekli(p, 1, f"bellek model {args.op} <öneri kimliği…|hepsi>"), now)
        else:
            satirlar = [ms.geri(now)]
        ms.haber_yaz(root, now)
    except (ms.SecimHatasi, locking.LockTimeout) as e:
        if args.json:
            print(json.dumps({"ok": False, "metin": str(e)}, ensure_ascii=False))
        else:
            print(f"bellek model: {e}", file=sys.stderr)
        return 2
    metin = "\n".join(satirlar)
    ctx._out(args, {"ok": True, "metin": metin}, metin + ("" if args.op in ("reddet", "geri") else
                                                          "\ngeri almak için: bellek model geri"))
    return 0


def _gerekli(p: list[str], n: int, kullanim: str) -> list[str]:
    from ..hosts.model_secim import SecimHatasi
    if len(p) < n:
        raise SecimHatasi(f"kullanım: {kullanim}")
    return p


def _arac_ozeti(d: dict) -> str:
    return ", ".join(f"{a['ad']} {a['model_sayisi']} model" if a["durum"] == "hazir" else f"{a['ad']} {_DURUM[a['durum']]}"
                     for a in d["araclar"] if a["durum"] != "yok") or "kurulu ajan aracı yok"


def _kota_metni(a: dict) -> str:
    out = []
    for k in a["kota"]:
        s = f"{k['havuz']} {k['pencere']} %{100 * k['kullanim']:.0f}"
        if k.get("sifirlanma"):
            s += f" (yenilenme {datetime.fromtimestamp(k['sifirlanma'], timezone.utc).astimezone():%d.%m %H:%M})"
        out.append(s)
    return " · ".join(out)


def _metin(d: dict) -> str:
    y = []
    for k in d["kademeler"]:
        y.append(f"{k['baslik']} ({k['aciklama']})")
        for i, h in enumerate(k["zincir"]):
            y.append(f"  {i + 1}. {h['ad']} · {h['ref']}" + (f" · {h['not']}" if h["not"] else ""))
        if k["zincir"] and k["simdi"] is None:
            y.append("  şu an kullanılabilir model yok")
        elif k["zincir"] and k["simdi"]["ref"] != k["zincir"][0]["ref"]:
            y.append(f"  şu an: {k['simdi']['ad']} ({k['simdi']['cli']}), geçici")
        if not k["zincir"]:
            y.append("  seçilmedi: " + ("onaylayana dek `--kademe` aşağıdaki öneriyi kullanır" if any(
                o["kademe"] == k["ad"] for o in d["oneriler"]) else f"`bellek model sec {k['ad']} <model>` ile seçin"))
    y += ["", "Araçlar: " + _arac_ozeti(d)]
    y += [f"  kota: {_kota_metni(a)}" for a in d["araclar"] if a["kota"]]
    if d["tarama"]["zaman"]:
        y.append(f"  son tarama {d['tarama']['yas_saat']:.0f} saat önce" + ("" if d["tarama"]["acik"] else " · dönemli tarama kapalı"))
    if d["olcum"]:
        from ..hosts.model_secim import olcum_metni
        y += ["", "Ölçüm: " + olcum_metni(d["olcum"])]
    y += [f"Bilgi: {b}" for b in d["bilgi"]]
    if d["oneriler"]:
        y += ["", "Öneriler (onaylamadan hiçbir şey değişmez)"]
        y += [f"  {o['id']}: {o['metin']}" for o in d["oneriler"]]
        y.append("  uygula: bellek model onayla <kimlik|hepsi> · reddet: bellek model reddet <kimlik|hepsi>")
    y.append("Kendiniz seçmek için: bellek model sec hafif haiku · seçenekler: bellek model liste")
    return "\n".join(y)


def _liste_metni(m: list[dict]) -> str:
    y, son, n, gizli = [], object(), 0, 0
    for x in m:
        bas = "Önerilenler" if x["onerilir"] else {"hafif": "Hafif", "orta": "Orta", "guclu": "Güçlü"}.get(x["kademe"], "Kademesi bilinmiyor")
        if bas != son:
            y.append(bas)
            son, n = bas, 0
        n += 1
        if n > LISTE_SATIR:  # OpenCode yüzlerce model bildirebilir
            gizli += 1
            continue
        fiyat = f"${x['girdi']:g}/${x['cikti']:g}" if x["cikti"] else "fiyat ?"
        y.append(f"  {x['ref']:<52} {x['ad'][:28]:<28} {fiyat}")
    if gizli:
        y.append(f"… {gizli} model daha (hepsi: --json)")
    return "\n".join(y + ["Fiyat: 1M token girdi/çıktı, API listesi (abonelikte ağırlık ölçüsü)"]) if y else ""
