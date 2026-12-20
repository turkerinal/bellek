"""İşleri zamanlama ve başka ajana devretme."""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from . import context as ctx
from .. import vault
from ..locking import LockBusy
from .sync import _onay_al


def cmd_zamanla(args) -> int:
    """S-165: OpenChamber olmadan zamanlanmış ajan görevi (işletim sisteminin zamanlayıcısı)."""
    from ..hosts import zamanla
    root = ctx.find_vault(args.vault)
    now = ctx.utcnow()
    try:
        if args.op == "liste":
            isler = zamanla.yukle()
            satir = [f"{ad}: {i.get('saat') or 'her ' + str(i.get('her_dk')) + ' dk'} · {i.get('ajan')} · {i.get('mod')} · "
                     f"{' '.join(i.get('istem', '').split())[:80]}" for ad, i in sorted(isler.items())]
            ctx._out(args, {"isler": isler}, "\n".join(satir) or "zamanlanmış görev yok")
            return 0
        if not args.ad:
            print("bellek zamanla: iş adı gerekli", file=sys.stderr)
            return 2
        if args.op == "sil":
            r = zamanla.sil(args.ad)
            ctx._out(args, r, f"{args.ad}: " + ("silindi" if r["silindi"] else "yoktu") +
                 (f" · kaldırılan: {len(r['kaldirilan'])}" if r["kaldirilan"] else ""))
            return 0 if r["silindi"] or r["kaldirilan"] else 1
        if args.op == "calistir":
            r = zamanla.calistir(root, args.ad, now)
            ctx._out(args, r, f"{args.ad}: {'tamam' if r['ok'] else 'BAŞARISIZ'} · {r['ozet']}")
            return 0 if r["ok"] else 1
        # ekle
        if args.yaz and not ctx._interactive_human():
            # Dosya değiştiren başsız iş, ajan oturumundan kullanıcının haberi olmadan kurulmasın.
            istek = {"baslik": "bellek — zamanlanmış yazma görevi",
                     "metin": f"Zamanlanmış görev '{args.ad}' dosya değiştirebilecek kipte kurulsun mu?\n\n"
                              f"İstem: {args.istem[:400]}\n\nOnaylıyor musunuz?", "eylem": "zamanla"}
            if not _onay_al(root, now, istek):
                print("bellek zamanla: --yaz onaylanmadı; hiçbir şey kurulmadı", file=sys.stderr)
                return 1
        r = zamanla.ekle(root, args.ad, args.istem or "", ajan=args.ajan, saat=args.saat, her_dk=args.her, yaz=args.yaz)
    except zamanla.ZamanlaError as e:
        print(f"bellek zamanla: {e}", file=sys.stderr)
        return 2
    ne = r.get("saat") or f"her {r.get('her_dk')} dk"
    ctx._out(args, r, "\n".join([f"{r['ad']}: {ne} · {r['ajan']} · {r['mod']} · zamanlayıcı {r['zamanlayici']}",
                             *[f"uyarı: {u}" for u in r["uyarilar"]], "sonuç her çalışmada hafızaya episode olarak yazılır"]))
    return 0


def cmd_devret(args) -> int:
    """Kullanıcı istediğinde işi öteki CLI'ye ver; sonucu yazdır, devri hafızaya kaydet."""
    from ..hosts import devir, devir_is
    if args.worktree or args.pay:
        if (not args.worktree or args.mode != "yaz" or not args.to or "hepsi" in args.to
                or args.tur != 1 or args.hakem or args.devam or args.review or args.isler or args.durdur):
            print("bellek devret: --worktree --mode yaz --to a,b --pay a=GÖREV --pay b=GÖREV gerekir; "
                  "hepsi, ikinci tur, hakem, devam, inceleme ve iş yönetimi ayrı çalışır", file=sys.stderr)
            return 2
    if args.isler or args.durdur:
        return _devret_isler(args)
    if args.review:
        return _devret_review(args)
    root = ctx.find_vault(args.vault)
    task = " ".join(args.gorev)
    yarim = None
    if devir_is.is_id_mi(args.devam):  # S-172: yarım işi iş kimliğiyle sürdür (hedef, oturum, mod, klasör kayıttan)
        yarim = devir_is.oku(args.devam)
        err = _devam_isi_denetle(args, yarim)
        if err:
            print(f"bellek devret: {err}", file=sys.stderr)
            return 2
        args.to = args.to or yarim["to"]
        args.devam = yarim["session"]
        args.cwd = args.cwd or yarim.get("cwd")
        args.model = args.model or yarim.get("model")
        task = devir_is.surdurme_istemi({**yarim, "durum": devir_is.durumu(yarim)}, task)
    if not args.to:
        print("bellek devret: --to gerekli (claude | opencode | agy | codex | hepsi)", file=sys.stderr)
        return 2
    if not task.strip():
        print("bellek devret: görev metni gerekli", file=sys.stderr)
        return 2
    try:
        targets = devir.hedefler(args.to)
    except devir.DevirError as e:
        print(f"bellek devret: {e}", file=sys.stderr)
        return 2
    atlanan = _engelli_hedefler(args, targets)
    if atlanan is None:
        return 2
    targets = [t for t in targets if t not in {a["to"] for a in atlanan}]
    args._atlanan = atlanan
    cwd = Path(args.cwd).expanduser() if args.cwd else Path.cwd()
    err = _codex_kasa_disi(root, cwd)
    if err:
        print(f"bellek devret: {err}", file=sys.stderr)
        return 2
    if args.worktree or len(targets) > 1 or "," in args.to or "hepsi" in args.to:
        return _devret_suru(args, root, targets, task, cwd)
    if args.tur != 1 or args.hakem:
        print("bellek devret: --tur ve --hakem sürü içindir (--to a,b ya da hepsi)", file=sys.stderr)
        return 2
    try:
        base = yarim.get("worktree_base") if yarim else None
        if base:
            from ..hosts import devir_worktree
            if cwd.resolve() != Path(yarim["cwd"]):
                raise devir.DevirError("çalışma ağacı işinde --cwd değiştirilemez")
            cwd = cwd.resolve()
            devir_worktree.dal_denetle(cwd)
        res = devir.run(targets[0], task, cwd=cwd, model=args.model, mode=args.mode, resume=args.devam,
                        timeout=args.timeout, efor=args.efor, takip=True, devam_eden=yarim["id"] if yarim else None,
                        worktree_base=base)
    except devir.DevirError as e:
        print(f"bellek devret: {e}", file=sys.stderr)
        return 2
    rec = _devir_kaydet(args, root, res, task)
    cont = devir.devam_komutu(res, str(root / "bellek"))
    d = {"to": res.to, "from": res.source, "ok": res.ok, "result": res.text, "session": res.session,
         "exit_code": res.exit_code, "seconds": round(res.seconds, 1), "record": rec, "continue": cont, **res.extra}
    model = res.extra.get("model") or "?"
    warn = ""
    if res.extra.get("model_ok") is False:
        warn = f"\nUYARI: istenen model {args.model}, çalışan model {model}"
        print(f"bellek devret: istenen model {args.model}, çalışan {model}", file=sys.stderr)
    ctx._out(args, d, f"{res.text}\n\n— devir {res.source} → {res.to} · {'tamam' if res.ok else 'BAŞARISIZ'} · "
                  f"model {model} · {res.seconds:.0f} sn · kayıt {rec or '-'} · iş {res.extra.get('is') or '-'} · "
                  f"sürdür: {cont}{warn}")
    return 0 if res.ok else 1


def _engelli_hedefler(args, targets: list[str]) -> list[dict] | None:
    """S-174: kotası dolan/girişi düşen hedef `hepsi`de atlanır (liste döner); açıkça seçilen hedef çalışır, yalnız
    uyarılır. Bütün hedefler engelliyse None (çağıran 2 ile çıkar)."""
    from ..hosts import devir_is
    try:
        eng = devir_is.engeller()
    except OSError:
        return []
    if not eng:
        return []
    hepsi = [t.strip() for t in args.to.split(",") if t.strip()] == ["hepsi"]
    out = []
    for t in targets:
        rec = eng.get(t)
        if not rec:
            continue
        ozet = (rec.get("ozet") or "")[:120]
        if hepsi:
            out.append({"to": t, "engel": rec["engel"], "is": rec["id"], "bitis": rec.get("bitis"), "ozet": ozet})
            print(f"bellek devret: {t} atlandı ({rec['engel']}, {rec.get('bitis')}: {ozet}); yine de denemek için "
                  f"--to {t}", file=sys.stderr)
        else:
            print(f"bellek devret: uyarı: {t} son devirde {rec['engel']} engeline takıldı ({rec.get('bitis')}: "
                  f"{ozet})", file=sys.stderr)
    if hepsi and len(out) == len(targets):
        print("bellek devret: bütün hedefler atlandı (kota/giriş); listeyi açıkça verin ya da sonra deneyin",
              file=sys.stderr)
        return None
    return out


def _devam_isi_denetle(args, rec: dict | None) -> str | None:
    """İş kimliğiyle devam: hedef kayıttan gelir; mod sessizce değişmez (`yaz` iş ancak açık `--mode yaz` ile sürer,
    Codex'in `devret --mode oku` önek kuralı yazma yetkisine dönüşmesin)."""
    from ..hosts import devir_is
    if rec is None:
        return f"iş bulunamadı: {args.devam} (liste: bellek devret --isler)"
    if not rec.get("session"):
        return f"işin oturum kimliği yok, sürdürülemez ({rec['id']}); görevi yeniden verin"
    if devir_is.durumu(rec) == devir_is.CALISIYOR:
        return f"iş hâlâ çalışıyor; önce durdurun: bellek devret --durdur {rec['id']}"
    if args.to and args.to != rec["to"]:
        return f"bu iş {rec['to']} oturumudur; --to {rec['to']} ile ya da --to vermeden sürdürün"
    if rec.get("mode") == "yaz" and not getattr(args, "_tek_mode", False):
        return f"iş yaz modundaydı; sürdürmek için --mode yaz açıkça verilmeli (ya da --mode oku)"
    return None


def _devret_isler(args) -> int:
    """`devret --isler`: bu cihazdaki son devir işleri; `--durdur <iş>`: çalışan devri durdurur (S-172)."""
    from ..hosts import devir_is
    if args.durdur:
        try:
            rec = devir_is.durdur(args.durdur)
        except devir_is.IsHatasi as e:
            print(f"bellek devret: {e}", file=sys.stderr)
            return 2
        cont = f"bellek devret --devam {rec['id']} --mode {rec.get('mode')} \"<yeni yönerge>\""
        ctx._out(args, {"is": rec["id"], "durduruldu": True, "continue": cont},
             f"durduruldu: {rec['id']} ({rec.get('to')}, {rec.get('mode')}). Asıl görevle sürdürmek için: {cont}")
        return 0
    isler = devir_is.liste(args.limit or 20)
    ctx._out(args, {"isler": isler}, "\n".join(devir_is.satir(r) for r in isler) or "devir işi yok")
    return 0


def _codex_kasa_disi(root: Path, cwd: Path) -> str | None:
    """Codex'ten devir korumalı alanın dışında çalışır (`.codex/rules/bellek.rules`); alt CLI çalışma dizinindeki proje
    ayarlarını ve kancalarını yükler. Codex'in yazabildiği bir klasörde (ör. /tmp) kanca tanımlayıp oradan devretmek
    korumalı alanı aşmak olurdu: Codex'ten devirde alt CLI yalnız kasa kökünde çalışır (kasanın kanca/ayar dosyaları
    bellek kapısının korumasında)."""
    from ..hosts import devir
    if devir.caller() != "codex":
        return None
    try:
        ayni = cwd.resolve() == root.resolve()
    except OSError:
        ayni = False
    return None if ayni else (f"Codex içinden devir yalnız kasa kökünde çalışır ({root}); başka klasör "
                              "(--cwd, -d ya da başka çalışma dizini) korumalı alanı aşmak olurdu")


class _TekSecenek(argparse.Action):
    """Seçenek bir kez verilir. `devret --mode`: Codex'in komut kuralı öneki (`devret --mode oku`) sorusuz geçirir;
    argparse tekrarda sonuncuyu alırdı, `--mode oku --mode yaz` (ya da `--mod=yaz`) yazma yetkisine dönerdi
    (Codex incelemesi, 2026-12-19)."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, "_tek_" + self.dest, False):
            parser.error(f"{option_string} bir kez verilir")
        setattr(namespace, "_tek_" + self.dest, True)
        setattr(namespace, self.dest, values)


def _suru_modelleri(spec: str | None, targets: list[str]) -> dict:
    """Sürüde `--model`: hedef başına `claude=haiku,codex=gpt-…`; tek değer ancak tek hedefe anlamlıdır."""
    if not spec:
        return {}
    if "=" not in spec:
        raise ValueError("sürüde --model hedef başına verilir: claude=haiku,codex=gpt-…")
    out = {}
    for parca in spec.split(","):
        t, _, m = parca.partition("=")
        t, m = t.strip(), m.strip()
        if t not in targets or not m:
            raise ValueError(f"--model: '{parca}' sürüdeki bir hedefe ait değil ({', '.join(targets)})")
        out[t] = m
    return out


def _devret_suru(args, root: Path, targets: list[str], task: str, cwd: Path) -> int:
    """Sürü: aynı görev paralel; her CLI'nin sonucu ayrı bölüm, ayrı hafıza kaydı. 0 hepsi tamam, 1 en az biri değil."""
    from ..hosts import devir
    if args.devam:
        print("bellek devret: sürüde --devam yok (her hedefin oturumunu ayrı sürdürün)", file=sys.stderr)
        return 2
    try:
        # Atlanan hedefin (S-174) modeli de geçerli sayılır: kullanıcı onu `hepsi` için vermişti.
        atlanan = [a["to"] for a in getattr(args, "_atlanan", [])]
        models = _suru_modelleri(args.model, targets + atlanan + ([args.hakem] if args.hakem else []))
    except ValueError as e:
        print(f"bellek devret: {e}", file=sys.stderr)
        return 2
    gorevler = {}
    try:
        if args.worktree:
            from ..hosts import devir_worktree
            gorevler = devir_worktree.paylastir(targets, args.pay, task)
            sonuclar = devir_worktree.calistir(root, cwd, targets, gorevler, timeout=args.timeout, models=models,
                                              efor=args.efor)
        else:
            sonuclar = devir.suru(targets, task, cwd=cwd, mode=args.mode, timeout=args.timeout, models=models,
                                  efor=args.efor, takip=True)
    except devir.DevirError as e:
        print(f"bellek devret: {e}", file=sys.stderr)
        return 2
    if args.tur == 2:
        sonuclar = devir.ikinci_tur(sonuclar, task, cwd=cwd, timeout=args.timeout, models=models, efor=args.efor,
                                    takip=True)
    items, parts = [], []
    for res in sonuclar:
        rec = _devir_kaydet(args, root, res, gorevler.get(res.to, task))
        cont = devir.devam_komutu(res, str(root / "bellek"))
        alan = ""
        if args.worktree:
            x = res.extra
            durum = {True: "bekleyen değişiklik var", False: "temiz"}.get(x.get("dirty"), "durum bilinmiyor")
            alan = (f"\nDal: {x['branch']} · {x['base'][:10]} → {x.get('head', '?')[:10]} · {durum}"
                    f"\nKlasör: {x['worktree']} · iş: {x.get('is') or '-'}")
        items.append({"to": res.to, "from": res.source, "ok": res.ok, "result": res.text, "session": res.session,
                      "exit_code": res.exit_code, "seconds": round(res.seconds, 1), "record": rec, "continue": cont,
                      **res.extra})
        parts.append(f"## {res.to} · {'tamam' if res.ok else 'BAŞARISIZ'} · model {res.extra.get('model') or '?'} · "
                     f"efor {res.extra.get('efor') or '-'} · "
                     f"{res.seconds:.0f} sn · kayıt {rec or '-'} · sürdür: {cont}{alan}\n{res.text}")
    tamam = sum(r.ok for r in sonuclar)
    d = {"suru": items, "ok": tamam == len(sonuclar), "tur": args.tur, "atlanan": getattr(args, "_atlanan", [])}
    alt = f"\n\n— sürü {sonuclar[0].source} → {', '.join(targets)} · {args.tur} tur · {tamam}/{len(sonuclar)} tamam"
    if args.hakem:
        try:
            h = devir.hakem(args.hakem, sonuclar, task, cwd=cwd, timeout=args.timeout,
                            model=models.get(args.hakem), efor=args.efor, takip=True)
        except devir.DevirError as e:
            h = devir.Sonuc(args.hakem, sonuclar[0].source, False, f"hakem başlamadı: {e}", None, 2, 0.0, {})
        rec = _devir_kaydet(args, root, h, "[hakem] " + task)
        d["hakem"] = {"to": h.to, "ok": h.ok, "result": h.text, "session": h.session, "record": rec,
                      "seconds": round(h.seconds, 1), **h.extra}
        parts.append(f"## HAKEM {h.to} · {'tamam' if h.ok else 'BAŞARISIZ'} · model {h.extra.get('model') or '?'} · "
                     f"{h.seconds:.0f} sn · kayıt {rec or '-'}\n{h.text}")
        alt += f" · hakem {h.to} {'tamam' if h.ok else 'BAŞARISIZ'}"
        d["ok"] = d["ok"] and h.ok
    ctx._out(args, d, "\n\n".join(parts) + alt)
    return 0 if d["ok"] else 1


def _devir_kaydet(args, root: Path, res, task: str) -> str | None:
    from ..hosts import devir
    rec = None
    if not args.no_record:
        now = ctx.utcnow()
        try:
            (w,) = vault.write_retry(root, [devir.episode_draft(res, task, ctx._scope(args, root))], now=now,
                                     turn_id=f"devir-{now}", session=getattr(args, "session", "") or "")
            rec = w.id if w.status == "written" else None
            if w.status == "written":
                ctx._autocommit(root, now, f"bellek: devir {res.source} → {res.to} {w.id}")
            elif w.status == "rejected":
                print(f"bellek: devir kaydı yazılmadı ({w.reason})", file=sys.stderr)
        except LockBusy:
            print("bellek: devir kaydı yazılamadı (kilit meşgul)", file=sys.stderr)
    return rec


def _devret_review(args) -> int:
    """`devret --review`: tanım + diff + test çıktısıyla taze bağlamlı, salt okunur inceleme (P2-7). Oturum geçmişi ve
    hafıza kartı gitmez. Çıkış: 0 PASS; 1 FAIL, inceleyici çalışmadı ya da hüküm satırı yok; 2 kullanım hatası."""
    from .. import inceleme
    from ..hosts import devir
    root = ctx.find_vault(args.vault)

    def hata(msg: str) -> int:
        print(f"bellek devret --review: {msg}", file=sys.stderr)
        return 2

    if args.mode == "yaz":
        return hata("inceleme yalnız salt okunurdur (--mode yaz verilemez)")
    if args.to not in devir.TARGETS:
        return hata(f"inceleme tek hedefe verilir: {', '.join(devir.TARGETS)}")
    if args.devam:
        return hata("taze bağlam: --devam verilemez (inceleme yeni oturumda başlar)")
    if args.test and args.test_output:
        return hata("--test ya da --test-output, ikisi birden değil")
    if args.test and devir.caller() == "codex":
        # Codex'in komut kuralı `devret --mode oku` önekini korumalı alan dışında sorusuz çalıştırır; `--test` keyfi
        # komuttur, bu yoldan korumalı alanı aşmasın (Codex incelemesi, 2026-12-19).
        return hata("Codex içinden --test verilemez (korumalı alan dışında komut olurdu): testi Codex'te çalıştırıp "
                    "çıktısını --test-output DOSYA ile verin")
    proj = Path(args.dir or args.cwd or os.getcwd()).expanduser().resolve()
    err = _codex_kasa_disi(root, proj)
    if err:
        return hata(err)
    if not proj.is_dir():
        return hata(f"proje klasörü yok: {proj}")
    task = " ".join(args.gorev).strip()
    try:
        spec = Path(args.spec).expanduser().read_text(encoding="utf-8", errors="replace") if args.spec else task
        if args.spec and task:
            spec = f"{spec.rstrip()}\n\n{task}"
        diff = inceleme.collect_diff(proj, args.diff)
        if not diff.text.strip():
            return hata(f"incelenecek değişiklik yok ({diff.range}); --diff <aralık> ver")
        tests = (inceleme.run_tests(args.test, proj) if args.test else
                 inceleme.read_tests(Path(args.test_output).expanduser()) if args.test_output else None)
        prompt = inceleme.build_prompt(spec, diff, tests)
    except OSError as e:
        return hata(f"--spec okunamadı: {e}")
    except inceleme.IncelemeError as e:
        return hata(str(e))
    try:
        res = devir.run(args.to, spec, cwd=proj, model=args.model, mode="oku", timeout=args.timeout, efor=args.efor,
                        allow_self=True, prompt=prompt, fresh=True)
    except devir.DevirError as e:
        return hata(str(e))
    verdict = inceleme.parse_verdict(res.text) if res.ok else None
    rec = None
    if not args.no_record:
        now = ctx.utcnow()
        try:
            (w,) = vault.write_retry(root, [inceleme.episode_draft(res, spec, diff, tests, verdict, ctx._scope(args, root))],
                                     now=now, turn_id=f"devir-{now}", session=getattr(args, "session", "") or "")
            rec = w.id if w.status == "written" else None
            if w.status == "written":
                ctx._autocommit(root, now, f"bellek: inceleme {res.source} → {res.to} {verdict or '-'} {w.id}")
            elif w.status == "rejected":
                print(f"bellek: inceleme kaydı yazılmadı ({w.reason})", file=sys.stderr)
        except LockBusy:
            print("bellek: inceleme kaydı yazılamadı (kilit meşgul)", file=sys.stderr)
    model = res.extra.get("model") or "?"
    d = {"review": True, "verdict": verdict, "to": res.to, "from": res.source, "ok": res.ok, "result": res.text,
         "session": res.session, "exit_code": res.exit_code, "seconds": round(res.seconds, 1), "record": rec,
         "diff_range": diff.range, "files": diff.files, "prompt_chars": len(prompt),
         "tests_exit_code": tests.exit_code if tests else None, **res.extra}
    tail = ("hüküm satırı yok: çıktıyı kendin oku, sonucu doğrulanmamış say" if res.ok and not verdict
            else "inceleyici çalışmadı" if not res.ok else "bulguları doğrula; inceleyicinin söylediği olarak aktar")
    ctx._out(args, d, f"{res.text}\n\n— inceleme {res.source} → {res.to} · hüküm {verdict or '-'} · diff {diff.range} "
                  f"({len(diff.files)} dosya) · model {model} · {res.seconds:.0f} sn · kayıt {rec or '-'} · {tail}")
    return 0 if verdict == "PASS" else 1
