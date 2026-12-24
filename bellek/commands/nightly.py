"""Gece turu ve zamanlanmış bakım."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import context as ctx
from .. import audit, night
from ..locking import LockBusy


def _night_llm(args, root: Path, now: str) -> int:
    # LLM denetimi ayrı bir adımdır (ağ, model kotası): SessionStart kancasında çalışmaz, zamanlayıcıdan ya da elle.
    import time
    from .. import constants as C, doktorbakim, gece, kartbakim, llm
    bakim = bool(getattr(args, "bakim", False))
    try:
        # S-125: art arda düşen halka bu koşuda zincirin sonuna (geçici; sıra ayarı değişmez).
        with llm.cli_call_budget(demote=llm.demoted_links(root, now),
                                 deadline=time.time() + C.get("gece_azami_sure_saat") * 3600) as budget:
            if bakim:
                # Gün içi bakım turu: ağır yinelenme denetimi yok (gecede 2-5 aday ölçüldü; ikinci tur kotayı
                # boşa harcardı); yalnız kart ve doktor bakımı.
                res = {"asked": 0, "archived": [], "errors": [], "skipped": "", "bakim": True}
            else:
                res = night.run_llm(root, now, dry_run=args.dry_run)
                if res["archived"] or res.get("superseded"):
                    ctx._autocommit(root, now, f"bellek: llm denetimi ({now[:10]}): {len(res['archived'])} yinelenen, "
                                           f"{len(res.get('superseded') or ())} çelişen/eskimiş arşivlendi")
            # S-125: doktor bakımına pay ayrılır — kart bakımı ortak bütçeyi tüketip doktoru aç bırakmasın.
            budget.reserve(C.get("doktor_cagri_payi"))
            # S-86: kart bakımı — kartta yer bulamayan kayıtları sohbet modeliyle arşivler ya da proje kapsamına taşır.
            kart = kartbakim.run_card(root, now, dry_run=args.dry_run)
            budget.release()
            res["kart"] = kart
            if kart["archived"] or kart["rescoped"] or kart.get("topics"):
                ctx._autocommit(root, now, f"bellek: kart bakımı ({now[:10]}): {len(kart['archived'])} arşiv, "
                                       f"{len(kart['rescoped'])} proje kapsamına taşındı, "
                                       f"{len(kart.get('topics') or ())} konu atandı")
            # S-120: doctor uyarılarından güvenle düzeltilebilenler (bayat kaynak, pinned Durum).
            dok = doktorbakim.run(root, now, dry_run=args.dry_run)
            res["doktor"] = dok
            dk, dp = dok["kaynak"], dok["pinned"]
            if dk["reanchored"] or dk["archived"] or dk.get("moved") or dp["updated"] or dok["tarih_onarimi"]:
                ctx._autocommit(root, now, f"bellek: doktor bakımı ({now[:10]}): {len(dk['reanchored'])} kaynak yenilendi, "
                                       f"{len(dk.get('moved') or ())} kaynak taşındı, "
                                       f"{len(dk['archived'])} arşiv, {len(dp['updated'])} pinned durum, "
                                       f"{len(dok['tarih_onarimi'])} tarih onarımı")
            if not args.dry_run:
                llm.record_chain_health(root, now, _chain_report(res, kart, dok))
    except Exception as e:  # noqa: BLE001 — zamanlanmış gece koşusu sessizce başarısız olamaz
        err_msg = f"{type(e).__name__}: {str(e)[:120]}"
        audit.count(root, now, "failopen_total", where="night:llm", error=type(e).__name__)
        if not args.dry_run:
            gece.record_run(root, now, ok=False, error=err_msg, bakim=bakim)
        print(f"bellek night --llm: hata: {err_msg}", file=sys.stderr)
        return 1
    ok = True
    if not args.dry_run:
        reasons = []
        if res.get("skipped"):
            reasons.append(res["skipped"])
        if res.get("errors"):
            reasons.append(f"llm hata ({len(res['errors'])}): {res['errors'][0].get('reason', '')}")
        if kart.get("skipped"):
            reasons.append(kart["skipped"])
        if kart.get("errors"):
            reasons.append(f"kart hata ({len(kart['errors'])}): {kart['errors'][0].get('reason', '')}")
        derr = dok["kaynak"]["errors"] + dok["pinned"]["errors"]
        if dok.get("skipped"):
            reasons.append(dok["skipped"])
        if derr:
            reasons.append(f"doktor bakımı hata ({len(derr)}): {derr[0].get('reason', '')}")
        ok = not reasons
        err_msg = "; ".join(reasons)[:200]
        if not ok:
            audit.count(root, now, "failopen_total", where="night:llm", reason=err_msg[:120])
        gece.record_run(root, now, ok=ok, error=err_msg, bakim=bakim, detail={
            "llm_asked": res.get("asked", 0),
            "llm_archived": len(res.get("archived") or ()),
            "llm_superseded": len(res.get("superseded") or ()),
            "llm_errors": len(res.get("errors") or ()),
            "kart_asked": kart.get("asked", 0),
            "kart_archived": len(kart.get("archived") or ()),
            "kart_rescoped": len(kart.get("rescoped") or ()),
            "kart_konu": len(kart.get("topics") or ()),
            "kart_ozet": len(kart.get("ozet") or ()), "kart_ozet_takilan": len(kart.get("ozet_takilan") or ()),
            "kart_oneri": (kart.get("oneri") or [])[:5],
            "kart_errors": len(kart.get("errors") or ()),
            "doktor_kaynak": len(dok["kaynak"]["reanchored"]) + len(dok["kaynak"]["archived"])
            + len(dok["kaynak"].get("moved") or ()),
            "doktor_pinned": len(dok["pinned"]["updated"]),
            "doktor_capped": bool(dok.get("capped")),
            "doktor_baski": dok.get("baski"),
            "doktor_kalan": doktorbakim.remaining_warnings(root, now)[:12],
            "doktor_kalan_ts": ctx.utcnow(),
            **_chain_detail(res, kart, dok),
        })
    ctx._out(args, res)
    return 0 if ok else 1


def cmd_night(args) -> int:
    if getattr(args, "env_file", None):
        from .. import gece
        try:
            os.environ.update(gece.load_env_file(Path(args.env_file)))
        except (OSError, gece.GeceError) as e:
            print(f"bellek night: --env-file okunamadı: {e}", file=sys.stderr)
            return 2
    root = ctx.find_vault(args.vault)
    now = ctx.utcnow()
    if not args.dry_run:  # S-191: her cihazda; motor ya da Python değiştiyse derlenmiş kopyalar yenilenir
        from .. import derleme
        derleme.tazele(root, now, "gece")
    # Çok cihazlı kasa (P3): tekil işler yalnız yönetici cihazda. Uydu turu atlar, nedenini söyler ve (LLM turunda)
    # gece/bakım durumuna yazar; zamanlayıcı hata saymaz. Yönetici seçilmemişse bugünkü gibi. Yazmayan
    # `night --dry-run` her cihazda çalışır.
    if getattr(args, "llm", False) or not args.dry_run:
        from .. import tekil
        bakim = bool(getattr(args, "bakim", False))
        tk = tekil.karar(root, "bakim" if bakim else "gece" if getattr(args, "llm", False) else "night", now)
        if not tk["izin"]:
            if getattr(args, "llm", False) and not args.dry_run:
                from .. import gece
                gece.record_skip(root, now, bakim=bakim, reason=tk["neden"])
            print(f"bellek night: atlandı — {tk['neden']}", file=sys.stderr)
            ctx._out(args, {"atlandi": True, "rol": tk["rol"], "neden": tk["neden"]})
            return 0
    if getattr(args, "llm", False):
        if args.dry_run:
            return _night_llm(args, root, now)
        # S-126: gece (03:30) ve gün içi bakım (15:30) turları aynı anda koşmaz. Bütçe 5 katına çıkınca bir tur
        # saatlerce sürebilir; ikisi aynı kayıtları aynı anda yeniden yazardı. Kilit doluysa bu tur ATLANIR
        # (hata değil, görünür): öteki tur zaten çalışıyor.
        from .. import gece
        from ..locking import WriteLock
        lk = WriteLock(root / ".locks" / "gece-llm.lock")
        try:
            lk.__enter__()
        except LockBusy:  # yalnız kilit alınamayınca; turun içindeki LockBusy bu bloğa düşmez
            bakim = bool(getattr(args, "bakim", False))
            gece.record_skip(root, now, bakim=bakim, reason="öteki LLM turu sürüyor (kilit: .locks/gece-llm.lock)")
            print("bellek night --llm: atlandı — öteki LLM turu sürüyor", file=sys.stderr)
            ctx._out(args, {"atlandi": True, "bakim": bakim})
            return 0
        try:
            return _night_llm(args, root, now)
        finally:
            lk.__exit__(None, None, None)
    res = night.run(root, now, dry_run=args.dry_run)
    if not args.dry_run:
        ctx._autocommit(root, now, f"bellek: gece turu ({now[:10]})")
        if (o := _ortak_oto(root, now)):
            res["ortak"] = o
    ctx._out(args, res)
    return 0


def _ortak_oto(root: Path, now: str) -> str:
    """Kullanıcının eklediği MCP/skill'i öteki CLI'lara ekler (setup/update/gece). Arıza işi bozmaz ama sessiz
    kalmaz: sayaçta failopen olarak görünür, doctor gösterir. Kapatmak: BELLEK_ORTAK=0."""
    if os.environ.get("BELLEK_ORTAK", "").strip() == "0":
        return ""
    from .. import ortak
    try:
        r = ortak.uygula(vault=root)
    except Exception as e:  # noqa: BLE001 — ayar eşitleme güncellemeyi/gece turunu düşürmez
        audit.count(root, now, "failopen_total", where="ortak", error=type(e).__name__)
        return f"ortak MCP/skill: atlandı ({type(e).__name__})"
    if r["hatalar"]:
        audit.count(root, now, "failopen_total", where="ortak", reason=r["hatalar"][0][:120])
    if not r["eklenen"] and not r["hatalar"] and not r.get("izin"):
        return ""
    return f"ortak MCP/skill: {len(r['eklenen'])} eklendi" + "".join(f"; izin: {x}" for x in r.get("izin", [])) + (f", {len(r['hatalar'])} HATA: {r['hatalar'][0]}" if r["hatalar"] else "")


def doktorbakim_kalan(root: Path, now: str) -> list[str]:
    from .. import doktorbakim
    return doktorbakim.remaining_warnings(root, now)[:12]


def _chain_report(*steps: dict) -> dict:
    """Koşunun birleşik zincir raporu (halka sağlığı kaydı için): son çalışan halka, tüm düşüşler."""
    out: dict = {"halka": "", "dusen": []}
    for st in steps:
        rep = (st or {}).get("llm") or {}
        if rep.get("halka"):
            out["halka"] = rep["halka"]
        out["dusen"] += [d for d in rep.get("dusen") or () if d not in out["dusen"]]
    return out


def _chain_detail(*steps: dict) -> dict:
    """Gece durumuna: son çalışan halka ve düşen halkalar (adımlar aynı zincir durumunu paylaşır; en son adımın
    raporu en günceldir)."""
    out = {}
    for st in steps:
        rep = st.get("llm") or {}
        if rep.get("halka"):
            out["halka"] = rep["halka"]
        if rep.get("dusen"):
            out["dusen"] = list(dict.fromkeys(rep["dusen"]))[:10]
    return out


def _gece_ozet_model(args) -> int:
    """S-156: kart özetinin modeli; `cli:model` seçer (deneme çağrısı geçerse), `-` gece arka ucuna döner."""
    from .. import gece, llm
    p = llm._ozet_model_path()
    try:
        if args.deger == "-":
            p.unlink(missing_ok=True)
        elif args.deger:
            m = llm.ozet_model_coz(args.deger)
            cfg = llm.ozet_config(llm.Config(cli=m["cli"], timeout=120.0), m)
            if llm.chat_json(cfg, 'YALNIZ şu JSON nesnesini döndür: {"tamam": true}').get("tamam") is not True:
                raise llm.LLMUnavailable("deneme çağrısı beklenen yanıtı vermedi")
            gece._write_private(p, json.dumps(m, ensure_ascii=False) + "\n")
            if m["cli"] == "agy":
                print("dikkat: Google, agy'nin başka araçlarca çağrılmasını tüketici planlarında desteklemiyor; "
                      "kendiliğinden çalışması hesabınızı riske atabilir. Kapatmak: bellek gece ozet-model -",
                      file=sys.stderr)
        m = llm.ozet_modeli()
    except (llm.LLMUnavailable, RuntimeError, ValueError, OSError) as e:
        print(f"bellek gece ozet-model: {e}; ayar değişmedi", file=sys.stderr)
        return 1
    ad = llm._link_label(m["cli"], m["model"]) if m else None
    ctx._out(args, {"ozet_model": ad}, f"kart özeti modeli: {ad or 'gece arka ucuyla aynı'}")
    return 0


def cmd_gece(args) -> int:
    """`bellek gece kur|durum|kaldir|bakim`: zamanlanmış gece LLM denetimi (S-67, S-107)."""
    from .. import gece
    now = ctx.utcnow()
    try:
        root = ctx.find_vault(args.vault)
    except SystemExit:
        if args.op == "kur":
            raise
        root = None
    if args.op == "durum":
        d = gece.status(root)
        lines = [f"gece LLM denetimi: {'AÇIK' if d['enabled'] else 'kapalı'}"]
        if (d.get("tekil") or {}).get("rol") == "uydu":
            lines.append(f"  {d['tekil']['neden']}")
        if d["enabled"]:
            if d.get("zincir"):
                lines.append("  yedek zinciri (sırayla denenir): "
                             + " → ".join(f"{i}. {x}" for i, x in enumerate(d["zincir"], 1)))
            elif d.get("backend") == "cli":
                lines.append(f"  arka uç: cli ({d['cli']}) · model: {d['model'] or 'CLI varsayılanı'}")
            else:
                lines.append(f"  arka uç: uç nokta ({d['base_host']}) · model: {d['model'] or 'varsayılan (llm.py)'}")
            sch = f"systemd ({d['saat']})" if d["scheduler"] == "systemd" else f"yok (elle · {d['saat']})"
            lines.append(f"  zamanlayıcı: {sch} · sonraki çalışma: {d['next_run'] or '-'}")
            if d.get("bakim_saat"):
                lines.append(f"  gün içi bakım turu (kart + doktor): systemd ({d['bakim_saat']}) · sonraki çalışma: "
                             f"{d.get('bakim_next_run') or '-'}")
            from .. import llm as _llm
            try:
                oz = _llm.ozet_modeli()
                d["ozet_model"] = _llm._link_label(oz["cli"], oz["model"]) if oz else None
            except _llm.LLMUnavailable as e:
                d["ozet_model"] = f"HATA: {e}"
            if d["ozet_model"]:
                lines.append(f"  kart özeti modeli: {d['ozet_model']}")
            if root is not None:
                dem = _llm.demoted_links(root, now)
                if dem:
                    lines.append(f"  geçici olarak zincirin sonunda (art arda düştü): {', '.join(dem)}")
        last = d.get("last_run")
        bk = d.get("bakim_last_run")
        for label, run in (("son gece turu", last), ("son bakım turu", bk)):
            if not run:
                continue
            if (sa := run.get("son_atlama")):
                lines.append(f"  {label} atlandı: {sa.get('ts')} · {sa.get('neden')}")
            if not run.get("ts"):
                continue
            if run.get("ok"):
                lines.append(f"  {label}: {run.get('ts')} · tamam (arşiv {run.get('llm_archived', 0) + run.get('llm_superseded', 0) + run.get('kart_archived', 0)}, "
                             f"taşınan {run.get('kart_rescoped', 0)}, konu {run.get('kart_konu', 0)})")
            else:
                lines.append(f"  {label}: {run.get('ts')} · HATA ({run.get('error') or 'bilinmiyor'})")
            if run.get("doktor_kaynak") or run.get("doktor_pinned"):
                lines.append(f"    doktor bakımı: {run.get('doktor_kaynak', 0)} kaynak düzeltildi, "
                             f"{run.get('doktor_pinned', 0)} pinned durum yenilendi")
            for o in (run.get("kart_oneri") or [])[:3]:
                lines.append(f"    kart önerisi (uygulanmadı): {o}")
        # Kalan uyarılar: en yeni turun anlık görüntüsü, ölçüm zamanıyla; `--tazele` doctor'u şimdi çalıştırır.
        snap = max((r for r in (last, bk) if r), key=lambda r: str(r.get("doktor_kalan_ts") or r.get("ts") or ""),
                   default=None)
        if getattr(args, "tazele", False) and root is not None:
            kalan, olcum = doktorbakim_kalan(root, now), f"{now} · şimdi ölçüldü"
        elif snap:
            kalan = snap.get("doktor_kalan") or []
            olcum = f"{snap.get('doktor_kalan_ts') or snap.get('ts')} · güncel için `bellek gece durum --tazele`"
        else:
            kalan, olcum = [], ""
        if snap or getattr(args, "tazele", False):
            lines.append(f"  kalan uyarılar (ölçüm: {olcum}): {len(kalan) or 'yok'}")
            for w in kalan[:6]:
                lines.append(f"    elle kalan uyarı: {w}")
            d["kalan"] = {"olcum": olcum, "uyarilar": kalan}
        if last:
            if last.get("halka"):
                lines.append(f"  son çalışan halka: {last['halka']}")
            for f in (last.get("dusen") or [])[:5]:
                lines.append(f"  düşen halka: {f}")
        elif d["enabled"]:
            lines.append("  son sonuç: henüz yok")
        ctx._out(args, d, "\n".join(lines))
        return 0
    if args.op == "ozet-model":
        return _gece_ozet_model(args)
    if args.op == "bakim":
        # S-125: yalnız gün içi bakım turunu kur/kaldır (gece kurulumuna, zincire ve deneme çağrılarına dokunmaz).
        cfg = gece.load_config()
        if getattr(args, "kapat", False):
            rem = gece.uninstall_bakim()
            ctx._out(args, {"removed": rem}, "kaldırıldı:\n" + "\n".join(rem) if rem else "bakım turu kurulu değil")
            return 0
        if not cfg or not cfg.get("env_file") or root is None:
            print("bellek gece bakim: önce `bellek gece kur` (gece LLM denetimi kapalı)", file=sys.stderr)
            return 2
        warns: list[str] = []
        saat = args.saat if args.saat != "03:30" else gece.bakim_saat(cfg.get("saat") or "03:30")
        try:
            got = gece.install_bakim(root, Path(cfg["env_file"]), gece.validate_saat(saat), warns)
        except gece.GeceError as e:
            print(f"bellek gece bakim: {e}", file=sys.stderr)
            return 2
        ctx._out(args, {"bakim_saat": got, "warnings": warns},
             (f"gün içi bakım turu kuruldu: {got} (kart + doktor bakımı)" if got else "kurulamadı")
             + "".join(f"\nuyarı: {w}" for w in warns))
        return 0 if got else 1
    if args.op == "kaldir":
        res = gece.uninstall(root, now=now)
        rem = res["removed"]
        ctx._out(args, res, "kaldırıldı:\n" + "\n".join(rem) if rem else "kurulu değil")
        return 0
    try:
        res = gece.install(
            root, base=args.base, cli=args.cli, model=args.model, key_env=args.key_env,
            key_file=args.key_file, provider=args.provider, saat=args.saat, now=now, zincir=args.zincir,
            timeout=args.timeout,
        )
    except gece.GeceError as e:
        print(f"bellek gece kur: {e}", file=sys.stderr)
        return 2
    for w in res.get("warnings") or ():
        print(f"bellek gece: {w}", file=sys.stderr)
    if res.get("zincir"):
        lines = ["gece LLM denetimi kuruldu · yedek zinciri: " + " → ".join(res["zincir"])
                 + f" (deneme çağrısında çalışan: {', '.join(res.get('zincir_calisan') or [])})"]
    elif res.get("backend") == "cli":
        lines = [f"gece LLM denetimi kuruldu · arka uç: cli ({res['cli']}) · model: {res['model'] or 'CLI varsayılanı'}"]
    else:
        lines = [f"gece LLM denetimi kuruldu · uç nokta: {res['base_host']} · model: {res['model'] or 'varsayılan (llm.py)'}"]
    if res["scheduler"] == "systemd":
        lines.append(f"zamanlayici: systemd (her gün {res['saat']}, Persistent=true)")
    else:
        lines.append("zamanlayici: yok")
        lines.append(res["manual"])
    ctx._out(args, {k: v for k, v in res.items() if k != "manual"}, "\n".join(lines))
    return 0
