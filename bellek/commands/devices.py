"""Cihaz kimliği, kayıt, rol ve yedek işlemleri."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from . import context as ctx


# ---------------------------------------------------------------- cihaz (çok cihazlı bellek, P1)
# Kimlik, kayıt ve rol. Yöneticiyi, modu ve özel kayıt iznini AÇMAK insan onayıdır (etkileşimli terminal + onay
# penceresi); ajan kendini yönetici yapamaz. Tanıtmak, ad değiştirmek ve özel kaydı KAPATMAK onaysızdır.

PAROLA_ISLERI = ("parola", "parola-hedef", "parola-uzak", "parola-ekle", "parola-sil", "parola-iptal", "parola-durum", "parola-yedek", "parola-geri")
_CIHAZ_PIN = ("cihaz parola-iptal", "is izin", "cihaz yonetici-ol", "cihaz ozel ac", "kutu es-ekle", "kutu izin", "kutu proje", "cihaz kur")


def _cihaz_onay(root: Path, now: str, baslik: str, metin: str, komut: str, pin: bool = False) -> bool:
    """Geri alınabilir cihaz ayarı tek dokunuş; yönetici olmak ve öbür cihazlara komut izni açmak (izin sisteminin
    gevşemesi) PIN. Ajan oturumundan da istenebilir: kararı kullanıcı verir (pencere, terminal ya da Telegram)."""
    from .. import duzey
    return ctx._insan_onayi(root, now, baslik, metin, {
        "tur": "cihaz", "komut": komut, "duzey": duzey.PIN if pin or komut.startswith(_CIHAZ_PIN) else duzey.DUGME},
        f"bellek cihaz: bu değişiklik insan onayı ister; kendi terminalinde çalıştır: ./bellek {komut}",
        "cihaz_non_interactive")


def _cihaz_satir(d: dict) -> str:
    k = d["kimlik"]
    ad = k.get("ad") or "(adsız)"
    t = "misafir" if k["misafir"] else ("tanıtıldı" if k["tanitildi"] else "TANITILMADI (`bellek cihaz tanit --ad <ad>`)")
    lines = [f"bu cihaz: {ad} · {k['id']} · {t}",
             f"rol: {d['rol']}" + ("" if d["yonetici_secili"] else " (yönetici seçilmedi: her cihaz her işi yapar)"),
             f"mod: {d['mod']}", f"özel kayıt: {'izinli' if d['ozel_izinli'] else 'KAPALI'}"]
    if d.get("hata"):
        lines.append(f"UYARI: {d['hata']}")
    return "\n".join(lines)



def _cihaz_yedek_oto(root: Path) -> None:
    """Senkron öncesi cihaz yedeği tazelemesi (S-132): kurulmamışsa sessiz; hata senkronu durdurmaz."""
    from .. import cihazyedek
    try:
        now = ctx.utcnow()
        pre = ctx._guard_pre(root)
        res = cihazyedek.otomatik(root, now)
        if res.get("yazilan"):
            ctx._engine_commit(root, now, f"bellek: cihaz yedeği tazelendi ({res.get('cihaz')})", pre,
                           (cihazyedek.DIZIN + "/",))
    except Exception as e:  # noqa: BLE001 - yedek senkronu düşürmez
        print(f"bellek: cihaz yedeği alınamadı ({type(e).__name__}: {str(e)[:160]})", file=sys.stderr)


def _cihaz_parcalari_geri(root: Path, tanitildi: bool, secim: str | None) -> None:
    """Setup adımı (S-134): yeni klonda kasadaki cihaz parçalarını yerine koyar. Hata setup'ı durdurmaz."""
    from .. import cihazyedek as cy
    try:
        res = cy.kurulumda_geri(root, tanitildi, secim)
    except (cy.YedekHata, OSError, ValueError) as e:
        print(f"  cihaz parçaları: kurulamadı ({str(e)[:160]})")
        return
    if res.get("atlandi"):
        if not res.get("sessiz"):
            print(f"  cihaz parçaları: {res['atlandi']}")
        return
    print(f"  cihaz parçaları ({res['cihaz']}): {len(res['konan'])} dosya kondu, {res['ayni']} zaten aynı"
          + (f", {len(res['atlanan'])} farklı olduğu için dokunulmadı" if res["atlanan"] else ""))
    for x in res["diger"]:
        print(f"    {x}")
    if res["birimler"]:
        print("    servis birimleri geri kondu, etkinleştirilmedi: systemctl --user daemon-reload; "
              "systemctl --user enable --now " + " ".join(b for b in res["birimler"] if not b.endswith("@.service")))


def _cihaz_kur(args, root: Path, now: str) -> int:
    """`bellek cihaz kur <kullanıcı@adres> --ad <ad>` (S-200): tek SSH bağlantısı, tek onay."""
    import json
    from .. import cihazgiris, cihazkur, isler, kutu
    hedef = args.deger or ""
    try:
        if not args.ad or not hedef:
            raise kutu.KutuError("kullanım: bellek cihaz kur <kullanıcı@adres> --ad <ad>")
        kimlik = str(Path(args.kimlik).expanduser()) if args.kimlik else next(
            (str(p) for p in (Path.home() / ".ssh" / a for a in ("id_ed25519_bellek", "id_ed25519")) if p.is_file()), "")
        if not kimlik or not Path(kimlik).is_file():
            raise kutu.KutuError("SSH anahtarı bulunamadı (`--kimlik <dosya>`)")
        secim = dict(h.partition("=")[::2] for h in args.hesap or [])
        if set(secim) - set(cihazkur.KLI) or not all(cihazgiris.EPOSTA.fullmatch(e) for e in secim.values()):
            raise kutu.KutuError("--hesap biçimi: claude=<e-posta>")
        if args.geri_al:
            return _cihaz_kur_geri(args, root, now, hedef, kimlik)
        engel = "istenmedi (--hesapsiz)" if args.hesapsiz else cihazgiris.engel()
        res = cihazkur.kur(
            root, hedef, args.ad, kimlik=kimlik, port=args.port, ajanlar=tuple(sorted(set(args.ajanlar.split(",")))) if args.ajanlar else (("claude",) if args.dar else cihazkur.KLI),
            is_izin=args.is_izin or (None if args.dar else isler.izin_oku()["seviye"]), tam=not args.dar,
            projeler={} if args.dar else cihazkur.tasinan_projeler(root), hesaplar={} if engel else {**cihazgiris.hesaplar(), **secim}, giris=cihazgiris.gir,
            giris_engeli=engel, kasa_uzak=args.kasa or "", yalniz_plan=args.plan,
            yaz=lambda s: print(s, file=sys.stderr if args.json else sys.stdout, flush=True),
            onay=lambda m: _cihaz_onay(root, now, "bellek — yeni cihaz kurulumu", m, f"cihaz kur {hedef} --ad {args.ad}"))
    except (kutu.KutuError, ValueError, OSError) as e:
        print(f"bellek cihaz kur: {e}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(res, ensure_ascii=False))
    elif not res.get("plan"):
        for x in res["notlar"]:
            print(x)
        if res["atlanan"] and not res.get("red"):
            print("Atlananlar:\n" + "\n".join(f"- {x}" for x in res["atlanan"]))
        if not res["tamam"] and not res.get("red"):
            print("Yarım kaldı. Aynı komutu yeniden çalıştırın. Kapsam değişmediyse ilk onay 2 saat geçerlidir. "
                  f"Vazgeçmek için: ./bellek cihaz kur {hedef} --ad {args.ad} --geri-al")
    return 0 if res["tamam"] else 1


def _cihaz_kur_geri(args, root: Path, now: str, hedef: str, kimlik: str) -> int:
    from .. import cihaz, cihazgeri
    from .device_password import cihaz_cikti
    ek, parola = "", None
    res = cihazgeri.geri_al(root, hedef, kimlik=kimlik, port=args.port,
                            yaz=lambda s: print(s, file=sys.stderr if args.json else sys.stdout, flush=True),
                            onay=lambda m: _cihaz_onay(root, now, "bellek — yarım cihaz kurulumunu geri alma", m, f"cihaz kur {hedef} --ad {args.ad} --geri-al"))
    if res["cikar"] and not cihaz.bul(root, res["cikar"]):  # eşleşmeden önce kesildiyse kaydı henüz bu kasaya inmemiştir
        subprocess.run([sys.executable, str(root / ".bellek" / "motor" / "bin" / "bellek"), "sync"], cwd=root, capture_output=True, timeout=600, check=False)
        if not cihaz.bul(root, res["cikar"]):
            res["kalan"].append(f"kasadaki cihaz kaydı henüz inmedi; eşitlemeden sonra: ./bellek cihaz cikar {res['cikar']}")
    if res["cikar"] and cihaz.bul(root, res["cikar"]):
        pre = ctx._guard_pre(root)
        c = cihaz.cikar(root, now, res["cikar"])
        if not c["zaten"]:
            ctx._engine_commit(root, now, f"bellek: yarım kurulan cihaz çıkarıldı ({res['cikar']})", pre, (c["yol"],))
        ek, parola = cihaz_cikti(root, now, c["kayit"])  # yarım kurulan cihaza parola eklenmiş olabilir
    ctx._out(args, {**res, "parola": parola}, "\n".join(["geri alındı" if res["tamam"] else "onay verilmedi; bir şey değişmedi" if res.get("red") else
                                    "geri alma eksik kaldı; aynı komut kalanından sürer", *(f"- {x}" for x in res["kalan"])]) + ek)
    return 0 if res["tamam"] and (parola is None or parola["tamam"]) else 1


def _cihaz_fark(args, root: Path, hedef: str | None) -> int:
    from .. import cihaz, kutu, yetenek
    esler = [(c, e["ad"]) for c, e in kutu.izin_oku()["esler"].items() if hedef in (None, c, e["ad"])]
    if len(esler) != 1:
        print("bellek cihaz fark: eşleşmiş cihazın adını yazın (" + (", ".join(a for _, a in esler) or "eşleşen yok") + ")", file=sys.stderr)
        return 2
    cid, ad = esler[0]
    uydu = kutu.es_kutusu(root, cid).get("yetenek")
    uydu = uydu if isinstance(uydu, dict) else {}
    ana = kutu.durum_oku(root).get("yetenek") or yetenek.ozet(root)
    f = yetenek.fark(ana, uydu, cihaz.kimlik()["id"]) if uydu else []
    ctx._out(args, {"ana": ana, "uydu": uydu, "fark": f}, f"{ad}: yetenek özeti henüz gelmedi (kutu servisi 0.140 ya da üstü olmalı)" if not uydu
             else f"{ad} bu cihazla aynı yetenekte." if not f else f"{ad} cihazında olmayanlar:\n" + "\n".join(f"- {x['ne']}: {x['neden']}" for x in f))
    return 0


def cmd_cihaz(args) -> int:
    """`bellek cihaz durum|tanit|liste|ad|cikar|yonetici-ol|mod|ozel` (çok cihazlı bellek, P1)."""
    from .. import cihaz
    root = ctx.find_vault(args.vault)
    now = ctx.utcnow()
    op = args.op
    deger = getattr(args, "deger", None)
    if op == "kur":
        return _cihaz_kur(args, root, now)
    if op == "fark":
        return _cihaz_fark(args, root, deger)
    if op in PAROLA_ISLERI:
        from . import device_password
        return device_password.cmd(args, root, now, _cihaz_onay)
    try:
        if op == "durum":
            d = cihaz.durum(root)
            ctx._out(args, d, _cihaz_satir(d))
            return 0
        if op == "liste":
            rows = cihaz.liste(root)
            lines = [f"{'*' if r['bu_cihaz'] else ' '} {r.get('ad') or '-'} · {r['id']} · {r['rol']}"
                     + (" · ÇIKARILDI" if r["durum"] == cihaz.CIKARILDI else "")
                     + (" · misafir" if r["misafir"] else "")
                     + f" · motor {r.get('motor') or '?'} · son görülme {r.get('son_gorulme') or 'bilinmiyor'}"
                     for r in rows] or ["kayıtlı cihaz yok (`bellek cihaz tanit --ad <ad>`)"]
            ctx._out(args, {"cihazlar": rows, "mod": cihaz.mod(root)}, "\n".join(lines))
            return 0
        if op == "tanit":
            pre = ctx._guard_pre(root)
            res = cihaz.tanit(root, now, ad=args.ad or deger,
                              surekli_acik=True if args.surekli_acik else None)
            k = res["kimlik"]
            if res.get("yazildi"):
                ctx._engine_commit(root, now, f"bellek: cihaz tanıtıldı ({k.get('ad') or k['id']})", pre, (res["yol"],))
            msg = (f"cihaz {'tanıtıldı' if res['yeni'] else 'kaydı tazelendi'}: {k.get('ad') or '-'} · {k['id']}"
                   + (" (misafir)" if k["misafir"] else "")
                   + ("" if args.ad or deger or not res["yeni"] else
                      "\nGeçici ad verildi; adlandır: `bellek cihaz ad <ad>`"))
            ctx._out(args, res, msg)
            return 0
        if op == "ad":
            yeni = args.ad or deger
            if not yeni:
                print("bellek cihaz ad: yeni ad gerekir (`bellek cihaz ad <ad>`)", file=sys.stderr)
                return 2
            pre = ctx._guard_pre(root)
            res = cihaz.ad_degistir(root, now, yeni)
            if res.get("yazildi"):
                ctx._engine_commit(root, now, f"bellek: cihaz adı {res['onceki']} → {yeni}", pre, (res["yol"],))
            ctx._out(args, res, f"cihaz adı: {res['onceki']} → {yeni}")
            return 0
        if op == "ozel":
            if deger not in ("ac", "kapat"):
                print("bellek cihaz ozel: `ac` (insan onayı) ya da `kapat`", file=sys.stderr)
                return 2
            k = cihaz.kimlik()
            if deger == "ac" and not _cihaz_onay(
                    root, now, "bellek — özel kayıt izni",
                    f"Bu cihaz ({k.get('ad') or k['id']}) private ve kişisel kayıtları indeksleyip karta ve aramaya "
                    "koyabilsin mi?" + (" Bu bir MİSAFİR (geçici) ortamdır." if k["misafir"] else ""),
                    "cihaz ozel ac"):
                return 1
            pre = ctx._guard_pre(root)
            res = cihaz.ozel_yaz(root, deger == "ac")
            ctx._engine_commit(root, now, f"bellek: cihaz {k['id']} özel kayıt {'açık' if deger == 'ac' else 'kapalı'}",
                           pre, ("policy.json",))
            ctx._out(args, res, f"özel kayıt bu cihazda {'İZİNLİ' if deger == 'ac' else 'KAPALI'} (policy.json)")
            return 0
        if op == "yonetici-ol":
            k = cihaz.kimlik()
            onceki = cihaz.ayar(root).get("yonetici")
            if onceki and onceki == k["id"]:
                print("bellek cihaz: bu cihaz zaten yönetici")
                return 0
            if k["misafir"] or not k["tanitildi"]:
                raise cihaz.CihazError("misafir cihaz yönetici olamaz" if k["misafir"]
                                       else "bu cihaz tanıtılmamış: önce `bellek cihaz tanit --ad <ad>`")
            if not _cihaz_onay(root, now, "bellek — yönetici cihaz",
                               f"Bu cihaz ({k.get('ad') or k['id']}) yönetici olsun mu? Gece LLM'i, bakım, motor "
                               "güncellemesi ve ana dal yalnız yöneticide çalışır."
                               + (f" Şimdiki yönetici: {onceki}." if onceki else ""), "cihaz yonetici-ol"):
                return 1
            pre = ctx._guard_pre(root)
            res = cihaz.yonetici_yaz(root, now)
            ctx._engine_commit(root, now, f"bellek: yönetici cihaz → {k.get('ad') or k['id']}", pre,
                           ("policy.json", f"{cihaz.KAYIT_DIR}/{k['id']}.json"))
            ctx._out(args, res, f"yönetici: {k.get('ad') or '-'} · {k['id']} (policy.json; depoyla öbür cihazlara gider)")
            return 0
        if op == "cikar":
            if not deger:
                print("bellek cihaz cikar: cihaz adı ya da kimliği gerekir", file=sys.stderr)
                return 2
            r = cihaz.bul(root, deger)
            if r is None:
                raise cihaz.CihazError(f"cihaz bulunamadı: {deger!r}")
            if not _cihaz_onay(root, now, "bellek — cihaz çıkarma",
                               f"{r.get('ad') or r['id']} ({r['id']}) cihazı çıkarılsın mı? Kaydı kapanır. Asıl kesme, "
                               "o cihazdaki GitHub belirtecini iptal etmektir.", f"cihaz cikar {deger}"):
                return 1
            pre = ctx._guard_pre(root)
            res = cihaz.cikar(root, now, deger)
            if not res["zaten"]:
                ctx._engine_commit(root, now, f"bellek: cihaz çıkarıldı ({r.get('ad') or r['id']})", pre, (res["yol"],))
            from .device_password import cihaz_cikti
            ek, parola = cihaz_cikti(root, now, r)
            ctx._out(args, {**res, "parola": parola}, f"cihaz {'zaten ' if res['zaten'] else ''}çıkarıldı: {r.get('ad') or '-'} · {r['id']}"
                            "\nGitHub belirtecini o cihazda iptal etmeyi unutma." + ek)
            return 0 if parola["tamam"] else 1
        if op == "mod":
            if deger not in cihaz.MODLAR:
                d = cihaz.ayar(root)
                ctx._out(args, d, f"mod: {d['mod']} (değiştir: `bellek cihaz mod {'|'.join(cihaz.MODLAR)}`)")
                return 0 if deger is None else 2
            if cihaz.mod(root) == deger:
                print(f"bellek cihaz: mod zaten {deger}")
                return 0
            a = cihaz.ayar(root)
            if deger == "dalli" and not a["yonetici"]:
                raise cihaz.CihazError("dallı mod için önce bir yönetici seç: yönetici olacak cihazda "
                                       "`bellek cihaz yonetici-ol`")
            if not _cihaz_onay(root, now, "bellek — senkron modu",
                               f"Senkron modu {a['mod']} → {deger} olsun mu? Bütün cihazlara depoyla gider.",
                               f"cihaz mod {deger}"):
                return 1
            pre = ctx._guard_pre(root)
            res = cihaz.mod_yaz(root, deger)
            ctx._engine_commit(root, now, f"bellek: senkron modu {a['mod']} → {deger}", pre, ("policy.json",))
            ctx._out(args, res, f"senkron modu: {deger} (policy.json)")
            return 0
    except cihaz.CihazError as e:
        print(f"bellek cihaz {op}: {e}", file=sys.stderr)
        return 1
    print(f"bellek cihaz: bilinmeyen işlem {op!r}", file=sys.stderr)
    return 2
