"""Cihazlar arası iş yönetimi."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .devices import _cihaz_onay

from . import context as ctx


# ---------------------------------------------------------------- cihazdan cihaza iş (S-135)
# İş vermek ve not işini kapatmak onaysızdır (kasaya kendi dosyasını yazar). Komut işini çalıştırmak hedef cihazın
# YEREL iznine bağlıdır (`bellek is izin`); izni gevşetmek ve onaylı komutu çalıştırmak insan onayıdır.

def _isler_sonrasi(root: Path) -> list[str]:
    """Senkron sonrası: sorusuz izinli komut işlerini çalıştırır; bekleyenleri söyler. Hata senkronu düşürmez."""
    from .. import isler
    lines = []
    try:
        for r in isler.otomatik_calistir(root, ctx.utcnow):
            c = f", çıkış {r['cikis']}" if r.get("cikis") is not None else ""
            lines.append(f"iş çalıştı: {r['baslik']} ({r['durum']}{c}) · sonuç sonraki senkronla gider")
        b = isler.bekleyenler(root, ctx.utcnow())
        if b:
            lines.append(f"bu cihaza bekleyen iş: {len(b)} — `bellek is liste` · `bellek is calistir`")
    except Exception as e:  # noqa: BLE001
        lines.append(f"işler denetlenemedi: {type(e).__name__}: {e}")
    return lines


def _is_onay_metni(rec: dict) -> str:
    ne = " ".join(rec["komut"]) if rec["tur"] == "komut" else rec.get("metin", "")
    return (f"{rec.get('kimden_ad')} ({rec.get('kimden')}) bu cihazda şunu çalıştırmak istiyor:\n\n{ne}\n\n"
            f"İş: {rec['baslik']} · kasa kökünde · zaman aşımı {rec.get('zaman_asimi')} sn. Çalıştırılsın mı?")


def _is_parser(s):
    """`bellek is` seçenekleri (ana ayrıştırıcıda ve `--` öncesi kalan seçenekleri yeniden okurken aynı)."""
    s.add_argument("--baslik", help="ver: işin kısa, anlaşılır adı (iş kimliğine ve commit iletisine girer)")
    s.add_argument("--not", dest="not_metni", help="ver: ajana yazılı iş · bitir/reddet: kısa sonuç notu")
    s.add_argument("--sure", help="ver: geçerlilik (varsayılan 24 saat; ör. 12, 3g)")
    s.add_argument("--zaman-asimi", type=int, help="ver: komutun en uzun süresi, saniye (varsayılan 600)")
    s.add_argument("--hepsi", action="store_true", help="liste: bitenler dahil hepsi")
    s.add_argument("--onayla", action="store_true", help="calistir <id>: misafir cihazda ajanın kendi onayı")
    s.add_argument("--hata", action="store_true", help="bitir: iş yapılamadı")
    s.add_argument("--cikis", type=int, help="bitir: çıkış kodu (misafirde elle çalıştırılan komut)")
    s.add_argument("--cikti-dosyasi", help="bitir: çıktıyı bu dosyadan al (misafirde elle çalıştırılan komut)")
    s.add_argument("--gonderen", action="append", help="izin: sorusuz çalıştırabilecek gönderen cihaz (tekrarlanır)")
    s.add_argument("--gonderen-cikar", action="append", help="izin: gönderen iznini kaldır")
    return s


def cmd_is(args) -> int:
    """`bellek is ver|liste|goster|calistir|bitir|reddet|izin` (S-135)."""
    from .. import cihaz, isler
    # `komut` REMAINDER'dır: hedeften sonra gelen seçenekler de içine düşer. `--` öncesi seçenek, sonrası komuttur.
    kalan = list(getattr(args, "komut", None) or [])
    i = kalan.index("--") if "--" in kalan else len(kalan)
    secenek, komut = kalan[:i], kalan[i + 1:]
    if secenek:
        ek = _is_parser(argparse.ArgumentParser(prog="bellek is", add_help=False))
        ek.add_argument("--json", action="store_true")
        ek.add_argument("--vault")
        try:
            ns = ek.parse_args(secenek)
        except SystemExit:
            return 2
        for k_, v_ in vars(ns).items():
            if v_ is not None and v_ is not False and v_ != []:
                setattr(args, k_, v_)
    root = ctx.find_vault(args.vault)
    now = ctx.utcnow()
    op = args.op
    hedef = getattr(args, "hedef", None)
    try:
        if op == "ver":
            if not hedef:
                print("bellek is ver: hedef cihaz gerekir (`bellek is ver <cihaz> --baslik … -- <komut>`)",
                      file=sys.stderr)
                return 2
            rec = isler.ver(root, now, hedef, args.baslik or "", komut=komut or None, metin=args.not_metni,
                            sure=args.sure, zaman_asimi=args.zaman_asimi)
            from .. import vcs
            vcs.commit(root, now, isler.ver_commit_iletisi(rec))
            ctx._out(args, rec, f"iş verildi: {rec['id']}\n  {rec['kimden_ad']} → {rec['kime_ad']} · {rec['tur']} · "
                            f"son {rec['son']}\n  senkronla gider (`bellek sync`); sonuç `bellek is goster {rec['id']}`")
            return 0
        if op == "liste":
            k = cihaz.kimlik()
            rows = isler.hepsi(root, now)
            if not args.hepsi:
                rows = [r for r in rows if r["durum"] == isler.BEKLIYOR or r["kime"] == k["id"] or r["kimden"] == k["id"]]
                rows = [r for r in rows if r["durum"] == isler.BEKLIYOR] or rows[-10:]
            def _koken(r) -> str:  # köken denetimi git geçmişi okur: satır başına bir kez
                if not (r["durum"] == isler.BEKLIYOR and r["kime"] == k["id"] and r["tur"] == "komut"):
                    return ""
                sor = isler.dogrula(root, r, now)
                return " · KÖKEN DOĞRULANAMADI: " + "; ".join(sor) if sor else ""
            lines = [isler.ozet_satiri(r) + _koken(r) for r in rows] or ["iş yok"]
            iz = isler.izin_oku()
            lines.append(f"bu cihaz: {k.get('ad') or k['id']} · komut izni "
                         + ("misafir (yalnız `--onayla` ile, ajanın kararı)" if k["misafir"] else
                            f"{iz['seviye']} · izinli gönderen: {', '.join(iz['gonderenler']) or 'yok'}"))
            ctx._out(args, {"isler": rows, "izin": iz}, "\n".join(lines))
            return 0
        if op == "goster":
            rec = isler.oku(root, hedef or "")
            if rec is None:
                raise isler.IsError(f"iş bulunamadı: {hedef!r}")
            rec["durum"] = isler.durum_of(rec, now)
            txt = [isler.ozet_satiri(rec)]
            if rec.get("tur") == "not":
                txt.append(rec.get("metin", ""))
            if rec.get("tur") == "komut" and rec.get("kime") == cihaz.kimlik()["id"] and rec["durum"] == isler.BEKLIYOR:
                sor = isler.dogrula(root, rec, now)
                txt.append("doğrulama: " + ("geçti" if not sor else "; ".join(sor)))
            p = isler.is_dizini(root, rec["id"]) / isler.CIKTI_DOSYA
            if p.is_file() and not isler.baglanti_var(root, rec["id"]):  # bağlantı kasa dışı dosyayı okuturdu
                txt.append("--- çıktı ---\n" + p.read_text(encoding="utf-8", errors="replace")[-4000:])
            ctx._out(args, rec, "\n".join(txt))
            return 0
        if op in ("bitir", "reddet"):
            rec = isler.oku(root, hedef or "")
            if rec is None:
                raise isler.IsError(f"iş bulunamadı: {hedef!r}")
            if op == "bitir" and rec.get("tur") == "komut" and not cihaz.kimlik()["misafir"]:
                raise isler.IsError("komut işi `bellek is calistir` ile çalışır; elle kapatmak için `bellek is reddet`")
            durum = isler.REDDEDILDI if op == "reddet" else (isler.HATA if args.hata else isler.BITTI)
            cikti = None
            if op == "bitir" and args.cikti_dosyasi:
                # Yalnız son CIKTI_AZAMI bayt okunur: büyük bir günlük dosyası bütünüyle belleğe alınmaz.
                with open(args.cikti_dosyasi, "rb") as f:
                    f.seek(0, os.SEEK_END)
                    f.seek(max(0, f.tell() - isler.CIKTI_AZAMI))
                    cikti = f.read().decode("utf-8", errors="replace")
            son = isler.sonuc_yaz(root, now, rec, durum, onay="elle", cikis=args.cikis, not_=args.not_metni,
                                  cikti=cikti)
            from .. import vcs
            vcs.commit(root, now, isler.sonuc_commit_iletisi(rec, son))
            ctx._out(args, son, f"iş {durum}: {rec['id']} · sonuç senkronla gider")
            return 0
        if op == "izin":
            k = cihaz.kimlik()
            eski = isler.izin_oku()
            seviye_yeni = hedef
            if not seviye_yeni and not args.gonderen and not args.gonderen_cikar:
                ctx._out(args, eski, f"komut izni: {eski['seviye']} · izinli gönderen: {', '.join(eski['gonderenler']) or 'yok'}"
                                 f" · {isler.izin_yolu()}")
                return 0
            if k["misafir"]:
                raise isler.IsError("misafir (bulut) cihazda yerel izin kalıcı değildir; komut `--onayla` ile çalışır")
            gon = set(eski["gonderenler"])
            for g in args.gonderen or []:
                gon.add(isler.hedef_bul(root, g)["id"])
            for g in args.gonderen_cikar or []:
                r = cihaz.bul(root, g)
                gon.discard(r["id"] if r else g)
            yeni = {"seviye": seviye_yeni or eski["seviye"], "gonderenler": sorted(gon)}
            if yeni["seviye"] not in isler.SEVIYELER:
                raise isler.IsError(f"bilinmeyen seviye: {yeni['seviye']!r} ({', '.join(isler.SEVIYELER)})")
            if isler.gevsetir_mi(eski, yeni) and not _cihaz_onay(
                    root, now, "bellek — cihazlar arası komut izni",
                    f"Bu cihazda ({k.get('ad') or k['id']}) öbür cihazların bıraktığı komut işleri için izin: "
                    f"{eski['seviye']} → {yeni['seviye']}; sorusuz çalıştırabilecek gönderenler: "
                    f"{', '.join(yeni['gonderenler']) or 'yok'}. Kasaya yazabilen her şey bu cihazlar adına iş "
                    "bırakabilir. Onaylıyor musun?",
                    f"is izin {yeni['seviye']}" + "".join(f" --gonderen {g}" for g in yeni["gonderenler"])):
                return 1
            res = isler.izin_yaz(yeni["seviye"], yeni["gonderenler"])
            ctx._out(args, res, f"komut izni: {res['seviye']} · izinli gönderen: {', '.join(res['gonderenler']) or 'yok'}")
            return 0
        if op == "calistir":
            k = cihaz.kimlik()
            izin = isler.izin_oku()
            if hedef:
                rec = isler.oku(root, hedef)
                if rec is None:
                    raise isler.IsError(f"iş bulunamadı: {hedef!r}")
                rec["durum"] = isler.durum_of(rec, now)
                adaylar = [rec]
            else:
                adaylar = isler.bekleyenler(root, now)
            if not adaylar:
                print("bu cihaza bekleyen iş yok")
                return 0
            from .. import duzey, otonom, vcs
            rc = 0
            for rec in adaylar:
                if rec["tur"] == "not":
                    print(f"not işi (ajan yapar, sonra `bellek is bitir {rec['id']}`): {rec['baslik']}\n"
                          f"  {rec.get('kimden_ad')} yazdı: {rec.get('metin', '')}")
                    continue
                sor = isler.dogrula(root, rec, now)
                if sor:
                    print(f"çalıştırılmadı: {rec['id']} — {'; '.join(sor)}", file=sys.stderr)
                    rc = 1
                    continue
                kr = isler.karar(rec, izin, k["misafir"])
                onay = "otomatik"
                if kr == "kapali" and not (hedef and getattr(args, "onayla", False) and ctx._interactive_human()):
                    print(f"bekliyor: {rec['id']} — bu cihazda komut işleri kapalı (`bellek is izin onayli`); "
                          f"komut: {' '.join(rec['komut'])}")
                    continue
                if kr != "otomatik":
                    if k["misafir"]:
                        if not (hedef and getattr(args, "onayla", False)):
                            print(f"bekliyor: {rec['id']} — misafir cihazda komut, iş kimliği ve `--onayla` ile "
                                  f"çalışır; komut: {' '.join(rec['komut'])}")
                            continue
                        onay = "misafir-ajan"
                    else:
                        # Otonom mod kullanıcının kendi ajanı içindir. Kökeni imzasız uzak komut her zaman sorulur;
                        # sorusuz çalışmasının yolu izindir (`bellek is izin serbest --gonderen <cihaz>`).
                        bakim = isler.bellek_guvenli(rec["komut"])
                        if not _cihaz_onay(root, now, f"bellek — iş: {rec['baslik']}", _is_onay_metni(rec),
                                           f"is calistir {rec['id']}", pin=not bakim):
                            rc = 1
                            continue
                        onay = "otonom" if bakim and otonom.kapsar(duzey.DUGME, root) else "insan"
                print(f"çalışıyor: {rec['id']} · {' '.join(rec['komut'])}", flush=True)
                son = isler.calistir(root, ctx.utcnow, rec, onay)
                vcs.commit(root, ctx.utcnow(), isler.sonuc_commit_iletisi(rec, son))
                c = f", çıkış {son['cikis']}" if son.get("cikis") is not None else ""
                print(f"  {son['durum']}{c} · çıktı: isler/{rec['id']}/{isler.CIKTI_DOSYA} · sonuç senkronla gider")
                if son["durum"] != isler.BITTI:
                    rc = 1
            return rc
    except (isler.IsError, cihaz.CihazError) as e:
        print(f"bellek is: {e}", file=sys.stderr)
        return 2
    print(f"bellek is: bilinmeyen işlem {op!r}", file=sys.stderr)
    return 2
