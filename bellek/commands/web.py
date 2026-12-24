"""`bellek web`: araçsız modelle, yalnız izinli sitelerde web görevi (`hosts/web_gorev.py`)."""

from __future__ import annotations

import shutil
import sys

from . import context as ctx
from .sync import _onay_al


def _hazir() -> tuple[bool, str]:
    try:
        from ..hosts import tarayici
    except ImportError:
        return False, "tarayıcı sürücüsü bu sürümde yok"
    return tarayici.hazir()


def _durum(args) -> int:
    from ..hosts import devir
    ok, metin = _hazir()
    ajanlar = {a: bool(shutil.which(a)) for a in devir.ARACSIZ_HEDEFLER}
    d = {"hazir": ok and any(ajanlar.values()), "tarayici": {"hazir": ok, "aciklama": metin}, "ajanlar": ajanlar}
    ctx._out(args, d, "\n".join([f"tarayıcı: {'hazır' if ok else 'HAZIR DEĞİL'} · {metin}",
                             *[f"{a}: {'kurulu' if v else 'yok'}" for a, v in ajanlar.items()]]))
    return 0 if d["hazir"] else 1


def onay_metni(eylem: dict) -> str:
    """Kullanıcının göreceği soru: olguları bellek yazar, modelin açıklaması ayrıca ve öyle olduğu belirtilerek geçer."""
    satir = [f"Web görevi bir sayfada şu {eylem.get('rol') or 'öğe'} öğesini kullanmak istiyor:", "",
             f"Sayfa: {eylem['url']}", f"Öğe: «{eylem.get('oge') or '(adsız)'}»"]
    if eylem.get("hedef"):
        satir.append(f"Hedef: {eylem['hedef']}")
    if eylem.get("metin"):
        satir.append(f"Yazılacak metin: «{' '.join(eylem['metin'].split())}»")
    return "\n".join([*satir, f"Modelin açıklaması (doğrulanmadı): {eylem['aciklama']}", "",
                      "Bu onay yalnız bu tek eylem içindir. Onaylıyor musunuz?"])


def _onay(args):
    def sor(eylem: dict) -> bool:
        from .. import duzey, otonom
        root = ctx.find_vault(args.vault)
        if not ctx._interactive_human() and otonom.kapsar(duzey.DUGME, root):
            # Otonom mod sormadan onaylardı; sayfanın yönlendirebileceği form/düğme eylemi insan görmeden yapılmaz.
            print("bellek web: otonom mod açık, onayı bir insan veremeyeceği için form/düğme eylemi yapılmadı",
                  file=sys.stderr)
            return False
        return _onay_al(root, ctx.utcnow(), {"baslik": "bellek — web eylemi", "metin": onay_metni(eylem), "eylem": "web"})
    return sor


def cmd_web(args) -> int:
    from ..hosts import devir, web_gorev
    if args.durum:
        return _durum(args)

    def hata(m: str) -> int:
        print(f"bellek web: {m}", file=sys.stderr)
        return 2

    istem = " ".join(args.gorev).strip()
    if not istem:
        return hata('görev metni gerekli: bellek web "<görev>" --site ornek.com')
    if not args.site:
        return hata("--site gerekli: model yalnız sizin yazdığınız sitelerde gezer, ör. --site ornek.com,belge.ornek.org")
    if not 1 <= args.sayfa <= 100:
        return hata("--sayfa 1-100 arası olmalı")
    if not 30 <= args.sure <= 3600:
        return hata("--sure 30-3600 saniye arası olmalı")
    ajan = args.ajan or next((a for a in devir.ARACSIZ_HEDEFLER if shutil.which(a)), None)
    if not ajan:
        return hata("claude ya da opencode kurulu olmalı")
    try:
        res = web_gorev.calistir(istem, ajan=ajan, model=args.model, efor=args.efor, siteler=args.site,
                                 sayfa_siniri=args.sayfa, sure_siniri=args.sure, onay=_onay(args))
    except devir.DevirError as e:
        return hata(str(e))
    d = {"ajan": res.to, "ok": res.ok, "result": res.text, "exit_code": res.exit_code, "seconds": round(res.seconds, 1),
         **res.extra}
    ek = "".join(f"\nonaylanmadı, yapılmadı: {e['aciklama']} ({e['url']})"
                 for e in [*res.extra.get("onay_bekleyen", []), *res.extra.get("onay_reddedilen", [])])
    ctx._out(args, d, f"{res.text}{ek}\n\n— web · {res.to} · {'tamam' if res.ok else 'BAŞARISIZ'} · model "
                  f"{res.extra.get('model') or args.model or '?'} · {len(res.extra['sayfalar'])} sayfa · {res.seconds:.0f} sn")
    return 0 if res.ok else (2 if res.exit_code == 2 else 1)
