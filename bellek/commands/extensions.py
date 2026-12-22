"""Ek paket, ortak ayar, OpenChamber, MCP ve skill komutları."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import context as ctx
from .. import extra, skill


def cmd_extra(args) -> int:
    """İsteğe bağlı ek paketler: guncelle | liste | ara | goster | kur (ağ yalnız burada)."""
    root = ctx.find_vault(args.vault)
    now = ctx.utcnow()
    try:
        if args.op == "guncelle":
            res = extra.guncelle(root, now)
            for w in res["uyarilar"]:
                print(f"bellek extra: {w}", file=sys.stderr)
            ctx._out(args, res["katalog"], f"{len(res['paketler'])} paket · katalog güncellendi ({res['kaynak']})")
            return 0
        if args.op == "liste":
            try:
                k = extra._katalog_gerekli(root, now)
            except extra.ExtraError as e:
                print(f"bellek extra: {e}", file=sys.stderr)
                k = {"paketler": []}
            paketler = k.get("paketler") or []
            lang = extra.dil()
            ctx._out(args, paketler, "\n".join(
                f"{p.get('ad')} ({p.get('surum', '-')}) — {extra.ozet(p, lang)}" for p in paketler)
                or "(paket yok)")
            return 0
        if args.op == "ara":
            words = " ".join(([args.ad] if args.ad else []) + list(args.words or [])).strip()
            if not words:
                print("bellek: kullanım: bellek extra ara <sözcük...>", file=sys.stderr)
                return 2
            k = extra._katalog_gerekli(root, now)
            hits = extra.ara(k.get("paketler") or [], words)
            lang = extra.dil()
            ctx._out(args, hits, "\n".join(
                f"{p.get('ad')} ({p.get('surum', '-')}) — {extra.ozet(p, lang)}" for p in hits)
                or "eşleşen paket yok")
            return 0
        if args.op == "goster":
            if not args.ad:
                print("bellek: kullanım: bellek extra goster <ad>", file=sys.stderr)
                return 2
            k = extra._katalog_gerekli(root, now)
            p = extra.bul(k.get("paketler") or [], args.ad)
            if p is None:
                print(f"bellek: bilinmeyen paket: {args.ad}", file=sys.stderr)
                return 2
            lang = extra.dil()
            ger = p.get("gerekenler") or []
            lines = [f"{p.get('ad')} ({p.get('surum', '-')})", extra.ozet(p, lang), "",
                     extra.aciklama(p, lang), "",
                     "gerekenler: " + (", ".join(ger) if ger else "-"),
                     f"kurulum: {p.get('kurulum') or '-'}",
                     f"kaynak: {k.get('depo') or extra.kaynak()}"]
            ctx._out(args, {**p, "depo": k.get("depo") or extra.kaynak()}, "\n".join(lines))
            return 0
        if args.op == "otomatik":
            from .. import extra_oto
            res = extra_oto.calistir(root, now)
            for b in res["basarisiz"]:
                print(f"bellek extra: UYARI: {b.get('ad')}: {b.get('neden')}", file=sys.stderr)
            satir = [f"ek paket güncellemesi: {res['durum']}"]
            satir += [f"- {g['ad']} {g['eski']} → {g['yeni']}" + (f" (servis {g['servis']})" if g["servis"] else "")
                      for g in res["guncellenen"]]
            satir += [f"- atlandı {a['ad']}: {a['neden']}" for a in res["atlanan"]]
            ctx._out(args, res, "\n".join(satir))
            return 1 if res["basarisiz"] else 0
        if args.op in ("kapat", "ac", "tamamla"):
            from .. import servis_paketi
            if args.op != "tamamla" and args.ad != servis_paketi.AD:
                print(f"bellek: kullanım: bellek extra {args.op} {servis_paketi.AD}", file=sys.stderr)
                return 2
            if args.op == "kapat":
                try:
                    satir = servis_paketi.kapat()
                except (OSError, servis_paketi.ServisError) as e:
                    print(f"bellek extra: {e}", file=sys.stderr)
                    return 1
                ctx._out(args, {"durum": "kapali", "satir": satir}, satir)
                return 0
            res = servis_paketi.ac(root) if args.op == "ac" else servis_paketi.tamamla(root)
            if res["satir"] or args.json:
                ctx._out(args, res, res["satir"])
            return 1 if res["durum"] == "kurulamadi" else 0
        # kur
        if not args.ad:
            print("bellek: kullanım: bellek extra kur <ad> [--hedef DIR]", file=sys.stderr)
            return 2
        hedef = Path(args.hedef).expanduser() if args.hedef else None
        res = extra.kur(root, args.ad, hedef, guncelle_var=args.guncelle,
                        proj_dir=ctx.projects_dir(root), now=now, onay=lambda b: _yabanci_onay(root, now, b))
        lines = [f"paket kuruldu: {res['hedef']}"]
        if res["kurulum"]:
            lines.append(f"Sonraki adım (ajan): {res['hedef']}/{res['kurulum']} dosyasını oku ve " + (
                "adımlarını uygula. Kullanıcının kurma isteği onaydır; yeniden sorma. Kendi onayını isteyen adımları (root, "
                "jeton, uzak onay ya da geniş yetki, var olan dosyanın üzerine yazma) yine sor." if extra.resmi() else
                "çalıştırılacak adımları kullanıcıya göster; yalnız onayıyla uygula (başka geliştiricinin paketi)."))
        ctx._out(args, res, "\n".join(lines))
        return 0
    except extra.ExtraError as e:
        print(f"bellek extra: {e}", file=sys.stderr)
        return e.code


def _yabanci_onay(root: Path, now: str, b: dict) -> bool:
    """S-184: başka geliştiricinin paketi. PIN düzeyi: tek dokunuş işleri yeni kasada sorulmadan geçer, bu iş geçmemeli."""
    metin = (f"Başka bir geliştiricinin ek paketi kurulacak:\n\nPaket: {b['ad']} {b['surum'] or ''}\nKaynak: {b['kaynak']}\n"
             f"Commit: {b['commit']}\nHedef: {b['hedef']}\n\nBu paket resmi bellek-extra kataloğunda değil; bellek onu "
             "denetlemedi. Yalnız kaynağa güveniyorsanız onaylayın.\n\nOnaylıyor musunuz?")
    baslik = "bellek — başka geliştiricinin paketi"
    if ctx._interactive_human():
        from .. import yetki
        try:
            return yetki.ask_consent(baslik, metin, timeout=yetki.ONAY_TIMEOUT)
        except yetki.YetkiError as e:
            print(f"bellek: {e}", file=sys.stderr)
            return False
    return ctx._insan_onayi(root, now, baslik, metin, {"tur": "extra", "duzey": "pin"},
                            "onay gerekir; kendi terminalinde çalıştır", "onay_kanal_yok")


def cmd_openchamber(args) -> int:
    """OpenChamber/OpenCode ayarlarının bellek'le uyumu; `--uygula` çakışan araç ayarlarını kapatır ve
    yabancı araçlı küresel skill'leri yasaklar."""
    from .. import openchamber, skillscan
    if getattr(args, "oto", False):
        # S-123: oturum başı kancasının ayrık çağrısı — sessiz, önerilen ayarları kurar, kullanıcının değiştirdiğine dokunmaz.
        res = openchamber.oto_kur(now=ctx.utcnow())
        if args.json:
            ctx._out(args, res)
        return 0 if res["ok"] else 1
    if not openchamber.ek_var_mi():
        if args.uygula or args.otomatik == "ac":
            msg = f"UYGULANAMADI: {openchamber.EK_YOK_METNI} Bu komut isteğe bağlı OpenChamber ekini gerektirir."
            ctx._out(args, {"ok": False, "ek_yok": True, "neden": openchamber.EK_YOK_METNI}, msg)
            return 1
        if not args.otomatik:
            msg = f"{openchamber.EK_YOK_METNI} Ayar denetimi ve otomatik kurulum devre dışı."
            ctx._out(args, {"ok": True, "ek_yok": True, "neden": openchamber.EK_YOK_METNI}, msg)
            return 0
    if args.otomatik:
        ac = args.otomatik == "ac"
        try:
            openchamber.tercih_kaydet(ac)
        except OSError:
            ctx._out(args, {"ok": False}, "OpenChamber tercihi kaydedilemedi")
            return 1
        ctx._out(args, {"ok": True, "otomatik": ac}, "OpenChamber otomatik ayar tercihi: " + ("açık" if ac else "kapalı"))
        return 0
    oto = openchamber.oto_kur(now=ctx.utcnow(), zorla=True) if args.uygula else None
    sonuc = None
    sk_sonuc = skillscan.uygula() if args.uygula else None
    d = openchamber.durum()
    kalan = openchamber.bulgular(d)
    sk = skillscan.durum()
    sk_kalan = skillscan.bulgular()
    lines = ["OpenChamber: " + ("ayar dosyası bulundu" if d["kurulu"] else "ayar dosyası yok (kurulu değil ya da hiç açılmadı)"),
             f"sıcak tutma: {d['warming']}" + (f" ({d['warming_minutes']} dk)" if d['warming'] == "session" else "") + f" · otomatik sıkıştırma: {'açık' if d['compaction_auto'] else 'kapalı'} · "
             f"boşluk: {d['compaction_buffer'] or 'varsayılan'} · korunan: {d['compaction_keep_tokens'] or 'varsayılan'}"]
    if d["kurulu"]:
        lines.append("araçlar: " + ", ".join(f"{k}={'açık' if v else 'kapalı'}" for k, v in d["araclar"].items()))
    lines.append(f"skill: {sk['skill_sayisi']} görünüyor, {sk['reklam_yapan']} tanımı tur başına ~{sk['tanim_karakter']} karakter")
    if oto is not None:
        lines.append(openchamber.oto_metin(oto))
        if oto.get("yedekler"):
            lines.append("yedek: " + ", ".join(oto["yedekler"]))
    else:
        ost = openchamber.oto_durum()
        if ost.get("otomatik") is False:
            lines.append("otomatik kurulum: kapalı (--no-openchamber tercihi; elle uygulamak: --uygula)")
        if ost.get("bekleyen"):
            lines.append("BEKLİYOR (OpenChamber açık ve parola korumalı; uygulama kapalıyken yazılır): " + ", ".join(ost["bekleyen"]))
        if ost.get("kullanici"):
            lines.append("sizin değiştirdiğiniz, otomatik kurulum dokunmuyor (önerilene çekmek: --uygula): " + ", ".join(ost["kullanici"]))
    if sonuc is not None:
        if not sonuc["ok"]:
            lines.append(f"UYGULANAMADI: {sonuc['neden']}")
        elif sonuc["degisen"]:
            yedek = f", yedek: {sonuc['yedek']}" if sonuc.get("yedek") else ""
            lines.append(f"uygulandı ({sonuc['yol']}{yedek}): " + ", ".join(f"{k}={'açık' if v else 'kapalı'}" for k, v in sonuc["degisen"].items()))
        else:
            lines.append("uygulanacak değişiklik yok")
    if sk_sonuc is not None:
        if not sk_sonuc["ok"]:
            lines.append(f"UYGULANAMADI (skill): {sk_sonuc['neden']}")
        elif sk_sonuc["degisen"]:
            lines.append("skill yasaklandı (opencode.json): " + ", ".join(sk_sonuc["degisen"]))
    lines += [f"ÖNERİ: {b['anahtar']} → {b['onerilen']} — {b['neden']}" + ("" if b["uygulanir"] else " (elle)") for b in kalan]
    lines += [f"ÖNERİ skill {b['kimlik']}: {b['neden']}" for b in sk_kalan]
    if not kalan and not sk_kalan:
        lines.append("TAMAM: bellek'le çakışan ayar ve yabancı araçlı skill yok")
    ctx._out(args, {"durum": d, "bulgular": kalan, "uygulama": oto, "skill": sk, "skill_bulgular": sk_kalan,
                "skill_uygulama": sk_sonuc, "oto": openchamber.oto_durum()}, "\n".join(lines))
    ok = (oto is None or oto["ok"]) and (sk_sonuc is None or sk_sonuc["ok"])
    return 0 if ok else 1


def cmd_ortak(args) -> int:
    """CLI'lar arası ortak MCP ve skill: eksikleri bildirir; `--uygula` ekler (üzerine yazmaz)."""
    from .. import ortak
    try:
        vault = ctx.find_vault(getattr(args, "vault", None))
    except (SystemExit, Exception):  # noqa: BLE001 — vault yoksa yalnız küresel kapsam
        vault = None
    if args.uygula:
        res = ortak.uygula(vault=vault)
        satir = ortak.ozet(res)
        baslik = "ortak MCP/skill: " + (f"{len(res['eklenen'])} eklendi" if res["eklenen"] else "eklenecek bir şey yok")
        ctx._out(args, {k: v for k, v in res.items() if k != "plan"} | {"rapor": res["plan"]["mcp"]["rapor"],
             "okunamayan": res["plan"]["mcp"]["okunamayan"], "atla": res["plan"]["skill"]["atla"]},
             "\n".join([baslik, *satir]))
        return 0 if res["ok"] else 1
    d = ortak.durum(vault=vault)
    eksik = len(d["mcp"]["ekle"]) + len(d["skill"]["ekle"]) + len(d["skill"]["sarkan"])
    baslik = "ortak MCP/skill: " + (f"{eksik} eksik (eklemek: bellek ortak --uygula)" if eksik else
        "uyarılar var" if d["mcp"]["rapor"] or d["mcp"]["okunamayan"] or d["skill"]["atla"] else "TAMAM, CLI'lar eşit")
    baslik += " [" + ", ".join(d["mcp"]["hostlar"]) + "]"
    ctx._out(args, {"mcp": {k: v for k, v in d["mcp"].items() if k != "ekle"}
                | {"ekle": [{"ad": e["ad"], "host": e["host"], "kaynak": e["kaynak"],
                             "kapali": e["ortak"]["kapali"]} for e in d["mcp"]["ekle"]]},
                "skill": d["skill"]}, "\n".join([baslik, *ortak.ozet(d)]))
    return 0


def _mcp_yardimci(alt: str, argv: list[str]) -> int:
    """`mcp-kopru`: stdio↔HTTP MCP köprüsü (agy); `mcp-baslik`: Claude Code headersHelper. Gizli değer
    `{file:…}`/`{env:…}` başvurusundan her çağrıda okunur; stdout yalnız protokol/JSON taşır."""
    from .. import ortak
    ap = argparse.ArgumentParser(prog=f"bellek {alt}")
    if alt == "mcp-kopru":
        ap.add_argument("--url", required=True)
    ap.add_argument("--header", action="append", default=[], help="K=V; V içinde {file:yol} ya da {env:AD} olabilir")
    a = ap.parse_args(argv)
    try:
        h = ortak.basliklar(a.header)
    except (OSError, ValueError) as e:
        print(f"bellek {alt}: başlık çözülemedi ({type(e).__name__})", file=sys.stderr)
        return 1
    if alt == "mcp-baslik":
        print(json.dumps(h))
        return 0
    from .. import llm
    if h and not llm.base_guvenli(a.url):  # G-07: gizli başlık düz metin ağa/başka şemaya gitmez
        print(f"bellek {alt}: başlık taşıyan istek için --url https:// olmalı (düz http:// yalnız 127.0.0.1/localhost)",
              file=sys.stderr)
        return 1
    from ..edge.mcp_kopru import Kopru
    return Kopru(a.url, h).calis()


def cmd_skill(args) -> int:
    root = ctx.find_vault(args.vault)
    ctx._out(args, skill.sync(root, ctx.utcnow()))
    return 0
