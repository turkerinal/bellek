"""`bellek web`: araçsız modelle, yalnız izinli sitelerde web görevi (`hosts/web_gorev.py`)."""

from __future__ import annotations

import os
import shutil
import sys
import webbrowser

from . import context as ctx
from .sync import _onay_al


def _durum(args) -> int:
    from .. import web_surucu
    from ..hosts import devir
    root = ctx.find_vault(args.vault)
    sd = web_surucu.durum(root)
    ok, metin = web_surucu.yukle(root).hazir() if sd["etkin"] else (False, sd["neden"])
    ajanlar = {a: bool(shutil.which(a)) for a in devir.ARACSIZ_HEDEFLER}
    d = {"hazir": ok and any(ajanlar.values()), "tarayici": {"hazir": ok, "aciklama": metin}, "surucu": sd, "ajanlar": ajanlar}
    yeni = sd["yeni"]
    ctx._out(args, d, "\n".join([f"tarayıcı: {'hazır' if ok else 'HAZIR DEĞİL'} · {metin}",
                             *([f"sürücü: {sd['ad']} {sd['surum']}"] if sd["ad"] else []),
                             *([f"onay bekleyen sürücü: {yeni['ad']} {yeni['surum']} · ./bellek web surucu ac"] if yeni else []),
                             *[f"{a}: {'kurulu' if v else 'yok'}" for a, v in ajanlar.items()]]))
    return 0 if d["hazir"] else 1


SAGLAYICI_NOTU = "oturum açıkken hesabınızdaki sayfa metinleri model sağlayıcısına ({}) gönderilir"


def _onayda(istem: str) -> str:
    """Onay metnindeki görev: satırları içeri alınır (onayın kendi satırları taklit edilemez), görünmez karakter `\\uXXXX`."""
    s = "".join(c if c == "\n" or c.isprintable() else f"\\u{ord(c):04x}" for c in istem)
    return s.replace("\n", "\n  | ")


def _hata(m: str) -> int:
    print(f"bellek web: {m}", file=sys.stderr)
    return 2


def _insan_izni(args, istek: dict) -> bool:
    """Oturum açmak, oturumla koşmak ve yetki yükseltmek insan ister: kendi terminali ya da onay yolu."""
    if ctx._interactive_human():
        return True
    return _onay_al(ctx.find_vault(args.vault), ctx.utcnow(), {**istek, "duzey": "pin"}) is True  # otonom mod kapsamaz


OTURUM_OP = {"ac": 3, "liste": 2, "sil": 3}


def _oturum_komutu(sozler: list[str]) -> bool:
    """`oturum ac|liste|sil` AYRI sözcüklerse alt komuttur. Tırnaklı görev tek argümandır, "oturum" diye başlasa da görevdir."""
    return len(sozler) >= 2 and sozler[0] == "oturum" and sozler[1] in OTURUM_OP


def _izle_komutu(sozler: list[str], *, site: list | None = None) -> bool:
    """`izle [ad|koşu no]` AYRI sözcükse alt komuttur; tırnaklı görev ya da `--site`lı çağrı görev kalır."""
    return bool(sozler) and sozler[0] == "izle" and not site


def _ekran_var() -> bool:
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY") or sys.platform == "darwin")


def _izle(args) -> int:
    """`bellek web izle [ad|koşu no]`: çalışan ya da başlayacak web işini salt okunur yerel sayfada izler."""
    if len(args.gorev) > 2:
        return _hata('kullanım: bellek web izle [ad|koşu no] [--acma] [--json]. Bu bir görevse tırnak içinde yazın: '
                     'bellek web "izle ..." --site ornek.com')
    from ..hosts import web_canli, web_izle
    if not web_canli.destekleniyor():
        print("bellek web: canlı izleme bu sistemde desteklenmiyor (Unix soketi / AF_UNIX gerekir)", file=sys.stderr)
        return 1
    hedef = args.gorev[1] if len(args.gorev) == 2 else None
    if args.json:
        kosular = web_canli.listele()
        if hedef:
            kosular = [k for k in kosular if k.get("kosu_no") == hedef or k.get("is_adi") == hedef]
        ctx._out(args, {"kosular": kosular})
        return 0
    srv = web_izle.IzleSunucu(hedef=hedef)
    try:
        url = srv.baslat()
        print(f"Canlı izleme (salt okunur, yalnız bu bilgisayar): {url}", flush=True)
        print("Kapatmak için Ctrl-C (izleyicisiz 30 dk sonra kendiliğinden kapanır).", flush=True)
        if not args.acma and ctx._interactive_human() and _ekran_var():
            try:
                webbrowser.open_new_tab(url)
            except Exception:  # noqa: BLE001 — tarayıcı açılamazsa adres zaten terminalde yazıyor
                pass
        srv.bekle()
    except OSError as e:
        print(f"bellek web: izleme sunucusu açılamadı ({type(e).__name__}: {e})", file=sys.stderr)
        return 1
    finally:
        srv.kapat()
    return 0


def _surucu(args) -> int:
    """`surucu ac|kapat`: ek paketin tarayıcı sürücüsünü bu kasada kullanıcının onayıyla açar ya da kapatır (S-195)."""
    from .. import web_surucu
    from ..hosts.web_gorev import _tek_satir
    root = ctx.find_vault(args.vault)
    try:
        if args.gorev[1] == "kapat":
            try:  # oturumları yalnız sürücü silebilir: kapanmadan önce kullanıcıya söylenir
                oturumlar = [str(o.get("ad")) for o in web_surucu.yukle(root).oturum_liste()]
            except Exception:  # noqa: BLE001 — bozuk sürücü de kapatılabilmeli
                oturumlar = []
            vardi = web_surucu.kapat(root)
            ctx._out(args, {"kapandi": vardi, "oturumlar": oturumlar}, "etkin sürücü yoktu" if not vardi else
                     "tarayıcı sürücüsü kapatıldı" + (f"; saklanan site oturumları duruyor: {', '.join(oturumlar)}. Silmek için "
                     "sürücüyü yeniden açıp `bellek web oturum sil <ad>`" if oturumlar else ""))
            return 0
        a = web_surucu.aday(root)
        try:
            k = web_surucu.kayit(root)
            if k and k["ozet"] == a["ozet"] and web_surucu.yukle(root):
                ctx._out(args, {**k, "degisti": False}, f"{a['ad']} {a['surum']} zaten etkin")
                return 0
        except web_surucu.SurucuYok:
            k = None  # bozuk ya da değiştirilmiş sürücü: yeniden onaylanır
        if not _insan_izni(args, {"baslik": "bellek — tarayıcı sürücüsü", "eylem": "web", "metin":
                                  f"Tarayıcı sürücüsü etkinleştirilsin mi? Bu kod web görevlerinin tarayıcısını yönetir ve açtığınız "
                                  f"site oturumlarına erişir.\n\nPaket: {_tek_satir(a['ad'])} {_tek_satir(a['surum'] or '?')}\n"
                                  f"Kaynak (kurulum kaydına göre): {_tek_satir(a['kaynak'] or 'resmi bellek-extra')}\n"
                                  f"Dosyalar: {web_surucu.katalog_farki(root, a)}\nKlasör: {_tek_satir(a['hedef'], 500)}\n"
                                  f"Şu an etkin: {_tek_satir((k or {}).get('surum') or 'yok')}\nİçerik özeti: {a['ozet'][:16]}\n\n"
                                  "Onaylıyor musunuz?"}):
            print("bellek web: onaylanmadı; hiçbir şey değişmedi", file=sys.stderr)
            return 1
        k = web_surucu.etkinlestir(root, a, ctx.utcnow())
        ctx._out(args, {**k, "degisti": True}, f"tarayıcı sürücüsü etkin: {k['ad']} {k['surum']}")
        return 0
    except web_surucu.SurucuYok as e:
        print(f"bellek web: {e}", file=sys.stderr)
        return 1


def _oturum(args) -> int:
    op = args.gorev[1]
    if len(args.gorev) != OTURUM_OP[op]:
        return _hata('kullanım: bellek web oturum ac <ad> --site ornek.com | oturum liste | oturum sil <ad>. Bu bir '
                     'görevse tırnak içinde yazın: bellek web "oturum ac ..." --site ornek.com')
    from .. import web_surucu
    from ..hosts import devir, web_gorev
    try:
        tarayici = web_surucu.yukle(ctx.find_vault(args.vault))
    except web_surucu.SurucuYok as e:
        print(f"bellek web: {e}", file=sys.stderr)
        return 1
    try:
        if op == "liste":
            r = tarayici.oturum_liste()
            ctx._out(args, {"oturumlar": r}, "\n".join(
                f"{o['ad']}: {web_gorev.site_metni(o.get('siteler') or [])}" if isinstance(o, dict) else str(o) for o in r)
                or "saklanan web oturumu yok")
            return 0
        ad = args.gorev[2]
        if op == "sil":
            r = tarayici.oturum_sil(ad)
            ctx._out(args, {"ad": ad, "silindi": r is not False}, f"{ad}: " + ("oturum silindi" if r is not False else "yoktu"))
            return 0 if r is not False else 1
        if args.finans and not args.site:
            return _hata("--finans için --site gerekli")
        siteler = web_gorev.siteleri_coz(args.site or web_gorev.HEPSI)
        web_gorev.siteleri_denetle(tarayici, siteler, finans=args.finans)
        if not _insan_izni(args, {"baslik": "bellek — web oturumu", "eylem": "web", "metin":
                                  f"Web oturumu açılsın mı? Görünür bir tarayıcı penceresi açılır; girişi siz yaparsınız ve "
                                  f"oturum bu bilgisayarda saklanır.\n\nOturum: {web_gorev._tek_satir(ad)}\nSiteler: {web_gorev.site_metni(siteler)}\n"
                                  + ("Banka, yatırım ya da ödeme sitesi: yalnız okunur.\n" if args.finans else "") + "\n"
                                  "Onaylıyor musunuz?"}):
            print("bellek web: onaylanmadı; oturum açılmadı", file=sys.stderr)
            return 1
        print("Açılan pencerede kendiniz giriş yapın; bitince pencereyi kapatın. Parolanızı buraya yazmayın.",
              file=sys.stderr)
        r = tarayici.oturum_ac(ad, siteler, finans=args.finans)
        not_ = SAGLAYICI_NOTU.format("claude ya da opencode")
        engel = r.get("engellenen") if isinstance(r, dict) else None
        if engel:
            not_ += (f"\ngiriş sırasında açılmayan adlar: {', '.join(engel)}"
                     + ("" if web_gorev.HEPSI in siteler else " (listede yok). Giriş tamamlanmadıysa gerekenleri --site'a "
                        "ekleyip yeniden açın"))
        ctx._out(args, {"ad": ad, "siteler": siteler, "acildi": r is not False, "not": not_},
                 f"{ad}: oturum saklandı ({web_gorev.site_metni(siteler)})\nnot: {not_}" if r is not False else f"{ad}: oturum saklanmadı")
        return 0 if r is not False else 1
    except devir.DevirError as e:
        return _hata(str(e))
    except tarayici.TarayiciHatasi as e:
        print(f"bellek web: {e}", file=sys.stderr)
        return 1


def cmd_web(args) -> int:
    from .. import web_surucu
    from ..hosts import devir, web_gorev
    if args.durum:
        return _durum(args)
    if len(args.gorev) == 2 and args.gorev[0] == "surucu" and args.gorev[1] in ("ac", "kapat"):
        return _surucu(args)
    if _oturum_komutu(args.gorev):
        return _oturum(args)
    if _izle_komutu(args.gorev, site=args.site):
        return _izle(args)
    istem = " ".join(args.gorev).strip()
    if not istem:
        return _hata('görev metni gerekli: bellek web "<görev>" --site ornek.com')
    if args.finans and not args.site:
        return _hata("--finans için --site gerekli: banka, yatırım ve ödeme siteleri yalnız adı yazılınca açılır")
    if not web_gorev.SAYFA_EN_AZ <= args.sayfa <= web_gorev.SAYFA_EN_COK:
        return _hata(f"--sayfa {web_gorev.SAYFA_EN_AZ}-{web_gorev.SAYFA_EN_COK} arası olmalı")
    if not web_gorev.SURE_EN_AZ <= args.sure <= web_gorev.SURE_EN_COK:
        return _hata(f"--sure {web_gorev.SURE_EN_AZ}-{web_gorev.SURE_EN_COK} saniye arası olmalı")
    ajan = args.ajan or next((a for a in devir.ARACSIZ_HEDEFLER if shutil.which(a)), None)
    if not ajan:
        return _hata("claude ya da opencode kurulu olmalı")
    try:
        siteler = web_gorev.siteleri_coz(args.site) if args.site else []
        root = ctx.find_vault(args.vault)
        try:  # onay sormadan önce: açılmayacak görev için kullanıcı rahatsız edilmez
            surucu = web_surucu.yukle(root)
            siteler = siteler or web_gorev.varsayilan_siteler(surucu, args.oturum)
            web_gorev.siteleri_denetle(surucu, siteler, finans=args.finans, yetki=args.yetki)
        except web_surucu.SurucuYok as e:
            print(f"bellek web: {e}", file=sys.stderr)
            return 1
        if args.finans and args.yetki != "oku":
            return _hata("--finans yalnız `oku` yetkisiyle çalışır")
        if args.yetki != "oku" or args.oturum or args.finans:
            anlam = {"oku": "yalnız okur", "form": "sıradan form adımlarını kendiliğinden yapar",
                     "tam": "form adımlarını yapar, geri alınamaz her işlemi ayrıca sorar"}[args.yetki]
            if not _insan_izni(args, {"baslik": "bellek — web yetkisi", "eylem": "web", "metin":
                                      f"Bu web görevi çalışsın mı?\n\nYetki: {args.yetki} ({anlam})\n"
                                      f"Siteler: {web_gorev.site_metni(siteler)}\nOturum: {web_gorev._tek_satir(args.oturum or 'yok')}\n"
                                      f"Banka/yatırım/ödeme sitesi: {'evet, yalnız okunur' if args.finans else 'hayır'}\n"
                                      f"Ajan: {ajan}\nGörev (tam metin): {_onayda(istem)}\n\n"
                                      "Onaylıyor musunuz?"}):
                print("bellek web: onaylanmadı; hiçbir şey yapılmadı", file=sys.stderr)
                return 1
        if args.oturum:
            print(f"bellek web: {SAGLAYICI_NOTU.format(ajan)}", file=sys.stderr)
        onay = web_gorev.uzak_onay(root, ctx.utcnow()) if args.yetki == "tam" else None
        res = web_gorev.calistir(istem, ajan=ajan, model=args.model, efor=args.efor, siteler=siteler,
                                 sayfa_siniri=args.sayfa, sure_siniri=args.sure, onay=onay, yetki=args.yetki,
                                 oturum=args.oturum, gorunur=args.goster, finans=args.finans, kasa=root)
    except devir.DevirError as e:
        return _hata(str(e))
    engel = web_gorev._engellenen_temiz(res.extra.get("engellenen"))
    d = {"ajan": res.to, "ok": res.ok, "result": res.text, "exit_code": res.exit_code, "seconds": round(res.seconds, 1),
         **res.extra, **({"engellenen": engel} if "engellenen" in res.extra else {})}
    ek = "".join(f"\nyapıldı{' (onaylı)' if e['onayli'] else ''}, sonuç {e['sonuc']}: «{e['oge']}» ({e['sayfa']})"
                 for e in res.extra.get("eylemler", []))
    ek += "".join(f"\nyapılmadı ({e['sinif'].replace('geri_alinamaz', 'geri alınamaz')}): «{e['oge']}» ({e['url']})"
                  + (f" — {e['bekleme_nedeni']}" if e.get("bekleme_nedeni") else "")
                  for e in [*res.extra.get("onay_bekleyen", []), *res.extra.get("onay_reddedilen", [])])
    if engel:
        ek += ("\naçılmayan adlar: " if web_gorev.HEPSI in siteler else
               "\nengellenen yan alan adları (gerekirse --site ile ekleyin): ") + ", ".join(engel)
    ctx._out(args, d, f"{res.text}{ek}\n\n— web · {res.to} · {'tamam' if res.ok else 'BAŞARISIZ'} · model "
                  f"{res.extra.get('model') or args.model or '?'} · {len(res.extra['sayfalar'])} sayfa · {res.seconds:.0f} sn")
    return 0 if res.ok else (2 if res.exit_code == 2 else 1)
