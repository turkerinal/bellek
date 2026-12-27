"""Git, GitHub ve senkronizasyon komutları."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from . import context as ctx
from .. import audit, extra
from .devices import _cihaz_yedek_oto
from .jobs import _isler_sonrasi


def cmd_git(args) -> int:
    from .. import vcs
    root = ctx.find_vault(args.vault)
    now = ctx.utcnow()
    if args.op == "init":
        res = vcs.init(root, now)
        ctx._out(args, res, f"git takibi açık: {res['repo']}" + (f" · commit {res['commit']}" if res.get("commit") else ""))
        return 0
    if not vcs.is_repo(root):
        ctx._out(args, {"repo": False}, "git takibi kapalı (`bellek git init`)")
        return 1
    if args.op == "remote":
        from .. import senkron
        if not ctx._interactive_human():
            print("bellek: uzak depo adresi yalnız etkileşimli terminalden yazılır (ajan oturumundan reddedildi)",
                  file=sys.stderr)
            return 1
        if not args.url:
            print("bellek: `bellek git remote <adres>` (adres: https://… ya da git@host:depo.git)", file=sys.stderr)
            return 1
        try:
            res = senkron.set_remote(root, args.url, args.name)
        except senkron.SyncError as e:
            print(f"bellek: {e}", file=sys.stderr)
            return 1
        # S-151: adresi kullanıcı kendi terminalinden değiştirdi: eski sabit hedef silinir, ilk gönderimde yenisi
        # sabitlenir.
        res["sabit_hedef_silindi"] = senkron.hedef_sil(root)
        ctx._out(args, res, f"uzak: {res['remote']} → {res['url']}\nUYARI: {res['uyari']}")
        return 0
    try:
        pend = vcs.pending(root)
    except RuntimeError as e:
        print(f"bellek: {e}", file=sys.stderr)
        return 1
    log = vcs._git(root, "log", "--oneline", "-5").stdout.strip()
    ctx._out(args, {"repo": True, "pending": pend, "log": log.splitlines()},
         f"commit edilmemiş: {len(pend)}\n{log}")
    return 0


def alt_islem(args, komut: str, islem, calistirma: tuple[str, ...], ayar: dict[str, str]) -> int | None:
    """`sync`/`update` alt işlemini eski adının işleyicisine verir (onaylar oradadır). None: çıplak komut, çağıran sürer.

    Alt işlem ile çalıştırma seçeneği karışırsa ya da ayar seçeneği alt işlemsiz verilirse kullanım hatasıdır:
    `sync --ac` sessizce senkron, `update --depo X` sessizce güncelleme başlatmasın."""
    op = getattr(args, "op", None)
    yanlis = [a for a in (calistirma if op else ayar) if getattr(args, a, None) not in (None, False)]
    if yanlis:
        ad = "--" + yanlis[0].replace("_", "-").replace("source", "from")
        print(f"bellek {komut}: {ad} " + (f"`{komut} {op}` ile kullanılmaz" if op else
              f"yalnız alt işlemle kullanılır: `bellek {komut} {ayar[yanlis[0]]} {ad}`"), file=sys.stderr)
        return 2
    return islem(args) if op else None


def cmd_sync(args) -> int:
    """Çok cihazlı senkron (S-59). Gönderim YALNIZ etkileşimli terminalde; onaylıysa otomatik modda (S-61)."""
    from .. import derleme, senkron
    rc = alt_islem(args, "sync", cmd_senkron,
                   ("kontrol", "no_push", "otomatik", "gecikme", "zamanli", "zamanlayici", "aralik"),
                   {"ac": "otomatik", "kapat": "otomatik", "sabitle": "hedef"})
    if rc is not None:
        return rc
    root = ctx.find_vault(args.vault)
    human = ctx._interactive_human()
    if getattr(args, "aralik", None) is not None and getattr(args, "zamanlayici", None) != "kur":
        # `--aralik` yalnız zamanlayıcı kurarken anlamlı; tek başına verilince sessizce tam senkron koşmasın.
        print("bellek sync: --aralik yalnız --zamanlayici kur ile kullanılır", file=sys.stderr)
        return 2
    if getattr(args, "zamanlayici", None):
        return _sync_zamanlayici(args, root, human)
    if getattr(args, "zamanli", False):
        # Yönetici zamanlayıcısı (S-128): yalnız dallı modda ve yalnız yönetici cihazda çalışır; başka yerde sessiz.
        from .. import vcs as _vcs
        cd = _vcs.cihaz_durumu(root)
        if cd["mod"] != _vcs.MOD_DALLI or cd["rol"] != _vcs.ROL_YONETICI:
            return 0
        args.otomatik = True
    if (not human and not args.kontrol and not args.no_push and not getattr(args, "otomatik", False)
            and senkron.otomatik_etkin(root)):
        # 0.95.0: etkileşimsiz ortam (ajan, zamanlayıcı, servis) TTY aranmadan otomatik yoldan gönderir:
        # private doğrulaması + fast-forward; ayar `senkron.otomatik=false` ile açıkça kapatılmadıkça.
        args.otomatik = True
        args.gecikme = 0
        args._elle_oto = True
    if getattr(args, "otomatik", False):
        gecikme = max(0, min(int(getattr(args, "gecikme", 0) or 0), 600))
        if gecikme:
            import time as _time
            _time.sleep(gecikme)
            try:
                st = senkron.load_state(root)
                st["son_tetik"] = ctx.utcnow()
                senkron.save_state(root, st)
            except OSError:
                pass
        _cihaz_yedek_oto(root)
        try:
            senkron.kilit_al(root, ctx.utcnow())
            res = senkron.run_auto(root, ctx.utcnow(), remote=args.remote, sayac_bekle=not getattr(args, "_elle_oto", False))
        except senkron.SyncError as e:
            print(f"bellek sync --otomatik: {e}", file=sys.stderr)
            return 1
        finally:
            senkron.kilit_birak(root)
            derleme.tazele(root, ctx.utcnow(), "senkron")  # S-191: yeni motor senkronla gelmiş olabilir
        if res.get("ok"):
            _isler_sonrasi(root)
        if args.json:
            ctx._out(args, res)
        elif not res.get("ok"):
            print(f"bellek sync --otomatik: {res.get('push_hata') or res.get('push_engellendi') or 'başarısız'}",
                  file=sys.stderr)
        elif getattr(args, "_elle_oto", False):
            print("senkron: " + ("gönderildi" if res.get("push") else res.get("gonderim_gereksiz") or "güncel")
                  + f" · {res.get('remote', '')}/{res.get('branch', '')}")
        return 0 if res.get("ok") else 1
    if not args.kontrol:
        _cihaz_yedek_oto(root)
    try:
        res = senkron.run(root, ctx.utcnow(), kontrol=args.kontrol, push=human and not args.no_push,
                          remote=args.remote)
    except senkron.SyncError as e:
        print(f"bellek sync: {e}", file=sys.stderr)
        return 1
    if not args.kontrol:
        derleme.tazele(root, ctx.utcnow(), "senkron")
    if args.kontrol:
        ctx._out(args, res, f"kontrol: {res.get('yapilacak')} · uzak {res['remote']}/{res['branch']}\n"
                        f"UYARI: {res['uyari']}")
        return 0
    lines = [f"senkron: {res['remote']}/{res['branch']} · "
             + ("birleştirildi" if res.get("merge") else "getirilecek yeni commit yok")]
    if res.get("mod") == "dalli":
        lines.append(f"cihaz dalları: rol {res.get('rol')} · gönderim hedefi {res.get('gonderim_hedefi')}"
                     + (f" · birleşen: {', '.join(res['birlesen_dallar'])}" if res.get("birlesen_dallar") else ""))
        if res.get("rol_degisti"):
            lines.append(res["rol_degisti"])
        if res.get("tutulan_yollar"):
            lines.append("cihaz dallarından gelen yöneticiye ait değişiklik alınmadı: "
                         + "; ".join(f"{e['dal']}: {e['yol']}" for e in res["tutulan_yollar"][:5]))
        if res.get("geri_donen_yollar"):
            lines.append("yönetici bu cihazın değişikliğini ana dala almadı; ana dalın sürümüne dönüldü: "
                         + ", ".join(res["geri_donen_yollar"][:5])
                         + " — istiyorsan değişikliği yönetici cihazda yap (politika için insan onayıyla)")
        if res.get("korunan_yollar"):
            lines.append("yönetici bu cihazın önceki değişikliğini almamıştı; bu cihazın yeni değişikliği korundu "
                         "ama ana dala yine alınmayacak: " + ", ".join(res["korunan_yollar"][:5])
                         + " — istiyorsan değişikliği yönetici cihazda yap (politika için insan onayıyla)")
    if res.get("bulgu_sayisi"):
        lines.append(f"gelen commit'lerde şüpheli {res['bulgu_sayisi']} kayıt: "
                     + "; ".join(f"{e['path']} ({e['reason']})" for e in res["bulgular"][:5])
                     + " — `bellek doctor` ve `bellek commit --onayla <yol>`")
    ind = res.get("indeks") or {}
    if ind.get("hata"):
        lines.append(f"indeks tazelenemedi: {ind['hata']}")
    elif ind:
        lines.append(f"indeks: +{ind.get('added', 0)} yeni, -{ind.get('removed', 0)} düşen, "
                     f"{ind.get('unverified', 0)} karantina")
    if args.no_push:
        lines.append("gönderilmedi (--no-push)")
    else:
        lines.append("gönderildi" if res.get("push") else res.get("push_engellendi") or "gönderilmedi")
    if res.get("push_hata"):
        lines.append(f"GÖNDERİM HATASI: {res['push_hata']}")
    lines += _isler_sonrasi(root)
    lines.append(f"UYARI: {res['uyari']}")
    ctx._out(args, res, "\n".join(lines))
    return 0 if res.get("ok") else 1


def _sync_zamanlayici(args, root, human: bool) -> int:
    """`bellek sync --zamanlayici kur|kaldir|durum`: yöneticinin birleştirme zamanlayıcısı (S-128; aralık S-136).
    Kurmak bu makinede kalıcı bir görev açar: yalnız kullanıcının etkileşimli terminalinden."""
    from .. import vcs as _vcs, zamanlayici
    op = args.zamanlayici
    if op == "kaldir":
        ctx._out(args, {"kaldirilan": zamanlayici.uninstall_sync()})
        return 0
    cd = _vcs.cihaz_durumu(root)
    if op == "durum":
        kurulu = zamanlayici.sync_installed()
        ctx._out(args, {"kurulu": kurulu, "mod": cd["mod"], "rol": cd["rol"],
                    "aralik_dk": zamanlayici.sync_aralik_kurulu() if kurulu else None})
        return 0
    if not human:
        print("bellek sync --zamanlayici kur: yalnız kullanıcının etkileşimli terminalinden kurulur", file=sys.stderr)
        return 1
    if cd["mod"] != _vcs.MOD_DALLI or cd["rol"] != _vcs.ROL_YONETICI:
        print("bellek sync --zamanlayici kur: yalnız dallı modda ve yönetici cihazda kurulur "
              f"(mod {cd['mod']}, rol {cd['rol']})", file=sys.stderr)
        return 1
    from ..gece import GeceError
    try:
        res = zamanlayici.install_sync(root, getattr(args, "aralik", None))
    except GeceError as e:
        print(f"bellek sync --zamanlayici kur: {e}", file=sys.stderr)
        return 2
    ctx._out(args, res, f"yönetici senkronu: {res['zamanlayici']} (her {res['aralik_dk']} dakikada)"
                    + "".join(f"\nUYARI: {w}" for w in res["uyarilar"]))
    return 0 if res["zamanlayici"] != "yok" else 1


def _onay_al(root: Path, now: str, istek: dict) -> bool:
    """S-165: GitHub kurulumu ve otomatik senkron onayı tek onay yolundan alınır: kullanıcının kendi terminalinde
    soru, ajan oturumunda sohbete yazılan onay kodu ya da Telegram (`_insan_onayi`, S-167)."""
    from .. import yetki
    if ctx._interactive_human():
        try:
            return yetki.ask_consent(istek["baslik"], istek["metin"], timeout=yetki.ONAY_TIMEOUT)
        except yetki.YetkiError as e:
            print(f"bellek: {e}", file=sys.stderr)
            return False
    # `duzey`: "pin" isteği otonom mod da kendiliğinden onaylamaz (geri alınamaz web işlemi, hesapla çalışma izni).
    baglam = {"tur": "onay", "eylem": istek["eylem"], **({"duzey": istek["duzey"]} if istek.get("duzey") else {})}
    return ctx._insan_onayi(root, now, istek["baslik"], istek["metin"], baglam,
                        "onay gerekir; kendi terminalinde çalıştır", "onay_kanal_yok")


def _onay_metin(istek: dict) -> str:
    from .. import githubkur
    if istek.get("eylem") == "senkron":
        return (f"bellek, bu vault için OTOMATİK senkronu açmak istiyor:\n\n"
                f"Uzak: {istek.get('remote') or 'origin'}\n"
                f"Etki: her oturum başında/sonunda vault uzak depoyla eşitlenir ve private olduğu doğrulanan\n"
                f"depoya gönderilir. Ayar policy.json'dadır (depoyla birlikte öteki cihazlara gider).\n\n"
                f"Onaylıyor musunuz?")
    return githubkur.onay_metni(istek.get("sahip") or "?", istek.get("depo") or githubkur.VARSAYILAN_DEPO)


def cmd_github(args) -> int:
    """`bellek github kur|baglan|durum`: private depo + otomatik senkron (S-61)."""
    from .. import github, githubkur, senkron, yetki
    now = ctx.utcnow()
    # `baglan` ikinci cihazda vault'u İLK kez klonlar: henüz vault yoktur, aranmaz.
    root = None if args.op == "baglan" else ctx.find_vault(args.vault)
    if args.op == "durum":
        sy = senkron_durum(root, now)
        d = {"senkron": sy}
        lines = []
        lines += _senkron_lines(sy)
        ctx._out(args, d, "\n".join(lines))
        return 0
    if args.op == "baglan":
        if not args.slug:
            print("bellek github baglan: kullanım `bellek github baglan <sahip>/depo [hedef]`", file=sys.stderr)
            return 2
        hedef = Path(args.hedef or (Path.home() / ctx.DEFAULT_VAULT_NAME)).expanduser()
        try:
            res = github.clone(args.slug, hedef)
        except github.GithubError as e:
            print(f"bellek github baglan: {e}", file=sys.stderr)
            return 1
        sy = senkron_durum(hedef, now) if hedef.exists() else {"otomatik": False}
        lines = [f"klonlandı: {res['hedef']} ({res['url']})", "şimdi kur:",
                 f"  cd {res['hedef']} && ./bellek setup"]
        if sy.get("otomatik"):
            lines.append("bu vault'ta otomatik senkron ZATEN açık (policy.json): `bellek setup` sonrası kendiliğinden eşitlenir")
        ctx._out(args, {**res, "senkron": sy}, "\n".join(lines))
        return 0
    # --- kur
    istek = {"eylem": "github", "sahip": args.sahip, "depo": args.depo or githubkur.VARSAYILAN_DEPO,
             "remote": args.remote or "origin", "aciklama": args.aciklama or "",
             "baslik": "bellek — GitHub'a private yedek"}
    istek["metin"] = _onay_metin(istek)
    if not _onay_al(root, now, istek):
        print("bellek github kur: onaylanmadı; hiçbir şey yapılmadı", file=sys.stderr)
        return 1
    try:
        res = githubkur.kur(root, now, sahip=args.sahip, depo=istek["depo"], aciklama=istek["aciklama"],
                            remote=istek["remote"])
    except (githubkur.KurError, github.GithubError, senkron.SyncError, yetki.YetkiError) as e:
        print(f"bellek github kur: {e}", file=sys.stderr)
        return 1
    audit.count(root, now, "github_kur", sonuc="tamam", eylem="github")
    ctx._out(args, res, "\n".join([f"GitHub yedeği hazır: {res['depo']} (PRIVATE)", *res["adimlar"],
                               "ikinci cihaz:", "  " + res["ikinci_cihaz"].replace("\n", "\n  ")]))
    return 0


def cmd_guncelleme(args) -> int:
    """`bellek update durum|kontrol|ac|kapat|uygula`, eski adı `guncelleme` (S-71): yeni sürüm kontrolü ve kendiliğinden güncelleme (S-183). Cihaz düzeyi ayar; vault'a yazmaz."""
    from .. import guncelleme
    now = ctx.utcnow()
    if args.op == "kapat":
        a = guncelleme.ayar_yaz(kontrol=False)
        ctx._out(args, a, "güncelleme kontrolü ve kendiliğinden güncelleme KAPATILDI (bu kullanıcı için; `bellek update ac` ile açılır)")
        return 0
    if args.op == "ac" or args.depo:
        try:
            a = guncelleme.ayar_yaz(kontrol=True if args.op == "ac" else None, depo=args.depo)
        except ValueError as e:
            print(f"bellek update: {e}", file=sys.stderr)
            return 1
        ctx._out(args, a, f"güncelleme kontrolü ve kendiliğinden güncelleme AÇIK · depo {a['depo']}" if a["kontrol"]
                 else f"güncelleme kontrolü KAPALI · depo {a['depo']}")
        return 0
    if args.op == "uygula":
        res = guncelleme.uygula_kilitli(ctx.find_vault(args.vault))
        lines = [f"{a['adim']}: {'ATLANDI' if a.get('uyari') else 'TAMAM' if a['kod'] == 0 else 'HATA'}" + (f"\n{a['cikti']}" if a["cikti"] else "")
                 for a in res["adimlar"]]
        lines.append("güncelleme TAMAM" if res["tamam"]
                     else "güncelleme YARIDA KALDI: hiçbir şey sıfırlanmadı; çıktıyı kullanıcıya göster")
        ctx._out(args, res, "\n".join(lines))
        return 0 if res["tamam"] else 1
    if args.op == "kontrol":
        res = guncelleme.kontrol(now)
        if getattr(args, "oto", False) and res.get("en_yeni"):
            try:
                oto = guncelleme.otomatik(ctx.find_vault(args.vault), now)
            except (Exception, SystemExit) as e:  # noqa: BLE001 — arka plan işi; kontrol sonucu yine yazılır
                oto = {"durum": f"hata: {type(e).__name__}"}
            res = {**res, "oto": oto}
            if oto["durum"] == "tamam":  # ek paket işlerini yeni motorun `update`i yaptı; bu süreç eski motordur
                ctx._out(args, res, f"kontrol: {res}")
                return 0
        if guncelleme.ayar()["kontrol"] and os.environ.get("BELLEK_EXTRA", "").strip() != "0":
            # S-116: ek paket katalog notu günde en çok bir kez tazelenir; ayrık süreçte, en iyi çaba.
            try:
                res = {**res, "extra": extra.tazele_gerekirse(ctx.find_vault(args.vault), now, max_yas_saat=1)}
            except Exception:  # noqa: BLE001 — arka plan işi komutun çıkışını değiştirmez
                pass
            # S-182: eski motordan yeni geçmiş ya da kurulumda ağı olmayan cihazda servis paketi burada tamamlanır.
            from .. import servis_paketi
            try:
                res = {**res, "servis": servis_paketi.tamamla(ctx.find_vault(args.vault))["durum"]}
            except (Exception, SystemExit):  # noqa: BLE001 — kasa bulunamasa da kontrol sonucu yazılır
                pass
        ctx._out(args, res, f"kontrol: {res}")
        return 0
    d = guncelleme.durum(now)
    lines = [f"güncelleme kontrolü: {'AÇIK' if d['kontrol'] else 'KAPALI'} · depo {d['depo']}",
             f"kurulu {d['kurulu']} · bilinen en yeni {d['en_yeni'] or 'henüz kontrol edilmedi'}"
             + (" · YENİ SÜRÜM VAR" if d["yeni_var"] else ""),
             f"son kontrol: {d['son_kontrol'] or '-'}" + (f" · hata: {d['hata']}" if d["hata"] else "")]
    o = d.get("oto")
    if isinstance(o, dict):
        ad = {"tamam": "kuruldu", "basarisiz": "BAŞARISIZ", "ertelendi": "ertelendi", "deniyor": "sürüyor"}
        lines.append(f"kendiliğinden güncelleme: {o.get('onceki')} → {o.get('surum')} {ad.get(o.get('durum'), '?')}"
                     + (f" · {o['neden']}" if o.get("neden") else ""))
    ctx._out(args, d, "\n".join(lines))
    return 0


def _senkron_hedef(args, root: Path, now: str) -> int:
    """S-151: kasanın gönderildiği sabit depo. Göstermek serbest; `--sabitle` yalnız kullanıcının kendi terminalinden
    (otonom mod dahil ajan oturumundan reddedilir, onay sorusu da sorulmaz)."""
    from .. import senkron, vcs as _vcs
    if not _vcs.is_repo(root) or not senkron.list_remotes(root):
        print("bellek sync hedef: uzak depo yok; önce `bellek github kur`", file=sys.stderr)
        return 1
    try:
        rem = senkron.resolve_remote(root, args.remote or senkron.otomatik_ayar(root)["uzak"])
    except senkron.SyncError as e:
        print(f"bellek sync hedef: {e}", file=sys.stderr)
        return 1
    if not args.sabitle:
        sabit = senkron.hedef_oku(root)
        e = senkron.etkin_hedef(root, rem)
        d = {"uzak": rem, "sabit": sabit, "simdiki": e["slug"], "adresler": e["urls"], "yerel": e["yerel"]}
        sab = ("bozuk (gönderim durur)" if sabit and sabit.get("bozuk") else
               sabit["slug"] if sabit else "yok (ilk gönderimde sabitlenir)")
        uy = "" if not sabit or sabit.get("bozuk") or e["yerel"] or sabit["slug"] == e["slug"] else \
            "\nUYARI: şimdiki hedef sabitten farklı; gönderim durur. Değişikliği sen yaptıysan: ./bellek sync hedef --sabitle"
        ctx._out(args, d, f"sabit hedef: {sab}\nşimdiki hedef ({rem}): {e['slug'] or ('yerel' if e['yerel'] else '?')}{uy}")
        return 0
    if not ctx._interactive_human():
        print("bellek sync hedef --sabitle: yalnız kullanıcının kendi terminalinden çalışır; ajan oturumundan "
              "(otonom mod dahil) reddedildi. Kendi terminalinde: ./bellek sync hedef --sabitle", file=sys.stderr)
        return 1
    try:
        res = senkron.hedef_sabitle(root, rem, now)
    except senkron.SyncError as e:
        print(f"bellek sync hedef: {e}", file=sys.stderr)
        return 1
    ctx._out(args, res, f"gönderim hedefi sabitlendi: {res['sabit']['slug']} (kasa yalnız bu depoya gönderilir)")
    return 0


def cmd_senkron(args) -> int:
    """`bellek sync durum|otomatik|hedef`, eski adı `senkron`: otomatik senkron onayı (S-61). Kapatmak onaysızdır (güvenli)."""
    from .. import onay, senkron
    root = ctx.find_vault(args.vault)
    now = ctx.utcnow()
    if args.op == "durum":
        sy = senkron_durum(root, now)
        ctx._out(args, sy, "\n".join(_senkron_lines(sy)))
        return 0
    if args.op == "hedef":
        return _senkron_hedef(args, root, now)
    if args.kapat:
        ayar = senkron.otomatik_ayar(root)
        if not ayar["otomatik"]:
            print("bellek sync: otomatik senkron zaten kapalı")
            return 0
        res = senkron.kapat(root, now, "kullanıcı kapattı")
        ctx._out(args, {**res, "uzak": ayar["uzak"]},
             "bellek sync: otomatik senkron KAPATILDI (kanca artık sync başlatmaz; elle `bellek sync` çalışır)")
        return 0
    if not args.ac:
        print("bellek sync otomatik: `--ac` (insan onayıyla aç) ya da `--kapat`", file=sys.stderr)
        return 2
    if not senkron.list_remotes(root):
        print("bellek sync otomatik --ac: uzak depo yok; önce `bellek github kur`", file=sys.stderr)
        return 1
    if senkron.otomatik_etkin(root):
        print("bellek sync: otomatik senkron zaten açık")
        return 0
    istek = {"eylem": "senkron", "remote": args.remote or senkron.otomatik_ayar(root)["uzak"],
             "baslik": "bellek — otomatik senkron onayı"}
    istek["metin"] = _onay_metin(istek)
    if not _onay_al(root, now, istek):
        print("bellek sync otomatik: onaylanmadı", file=sys.stderr)
        return 1
    try:
        res = onay.perform(root, now, istek)
    except Exception as e:  # noqa: BLE001 — ileti kullanıcıya
        print(f"bellek sync otomatik: {e}", file=sys.stderr)
        return 1
    ctx._out(args, res, f"otomatik senkron açık · uzak {res['uzak']} (policy.json; depoyla birlikte gider)")
    return 0


def _senkron_lines(sy: dict) -> list[str]:
    lines = [f"otomatik senkron: {'AÇIK' if sy.get('otomatik') else 'kapalı'}"
             + (f" · uzak {sy.get('uzak')}" if sy.get("uzaklar") else " · uzak depo yok")]
    son = sy.get("son") or {}
    if son:
        lines.append(f"son senkron: {son.get('ts')} · {'tamam' if son.get('ok') else 'HATA'}"
                     f" · çekilen {son.get('cekilen', 0)} · gönderilen {son.get('gonderilen', 0)}"
                     + (f" · {son['hata']}" if son.get("hata") else ""))
    elif sy.get("otomatik"):
        lines.append("son senkron: henüz yok")
    gz = sy.get("gizlilik") or {}
    if gz.get("slug"):
        lines.append(f"private doğrulaması: {gz['slug']} · "
                     + ("private" if gz.get("private") else "PUBLIC") + f" · {gz.get('ts')}")
    lines += [f"UYARI: {w}" for w in sy.get("uyarilar") or []]
    return lines


def senkron_durum(root: Path, now: str) -> dict:
    from .. import senkron
    try:
        return senkron.durum(root, now)
    except (OSError, RuntimeError, ValueError) as e:  # noqa: BLE001 — durum okunamadı: görünür, komut düşmez
        return {"otomatik": False, "uzaklar": [], "hata": f"{type(e).__name__}: {e}", "uyarilar": []}
