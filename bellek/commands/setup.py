"""Kasa ve host kurulumu."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import sync
from . import context as ctx
from .. import audit, index, vault
from .devices import _cihaz_parcalari_geri
from .update import _katalog_oto_tazele


def _setup_target(path: str | None) -> Path:
    """`setup` hedefi: verilen yol; verilmezse içinde bulunulan vault; o da değilse yapılandırmadaki vault; o da
    değilse eski varsayılan `~/bellek` (vault ise; yerinde güncellenir); hiçbiri değilse `~/bellek-vault`.
    `setup ~/bellek-vault` verildiğinde hedef henüz boş/yoksa ve eski `~/bellek` taşınmamış bir kasa ise ikinci
    boş kasa açılmaz: eski kasa yerinde güncellenir (S-129).
    Taşınmış (eski) kasa hedef olmaz: yeni yeri söyleyip durur."""
    from .. import kasa

    def _tasinmis(p: Path) -> Path:
        t = kasa.tasindi(p)
        if t:
            raise SystemExit(kasa.tasindi_iletisi(p, t))
        return p

    if path:
        p = _tasinmis(Path(path).expanduser().resolve())
        default_new = (Path.home() / ctx.DEFAULT_VAULT_NAME).resolve()
        bos_hedef = not p.is_symlink() and (not p.exists() or (p.is_dir() and not any(p.iterdir())))
        if p == default_new and bos_hedef:
            legacy = (Path.home() / ctx.LEGACY_VAULT_NAME).resolve()
            try:
                cv = ctx._config_vault()
            except ValueError:
                cv = None
            cv_ok = cv is None or cv.expanduser().resolve() == legacy
            if vault.is_vault(legacy) and not kasa.tasindi(legacy) and cv_ok:
                return legacy
        return p
    here = Path.cwd().resolve()
    if vault.is_vault(here):
        return _tasinmis(here)
    try:
        cv = ctx._config_vault()
    except ValueError:
        cv = None
    if cv and vault.is_vault(cv) and not kasa.tasindi(cv):
        return cv.resolve()
    legacy = (Path.home() / ctx.LEGACY_VAULT_NAME).resolve()
    if vault.is_vault(legacy) and not kasa.tasindi(legacy):
        return legacy
    root = (Path.home() / ctx.DEFAULT_VAULT_NAME).resolve()
    if root.exists() and not vault.is_vault(root) and (not root.is_dir() or any(root.iterdir())):
        raise SystemExit(f"bellek: varsayılan vault yeri {root} dolu ve vault değil; hedefi açıkça ver: "
                         "`bellek setup <klasör>`")
    return root


def _setup_projects(root: Path, explicit: str | None) -> Path:
    """Proje çalışma klasörünü oluşturur ve yapılandırmaya yazar. Yapılandırma başka bir vault'u
    gösteriyorsa ona dokunulmaz (kullanıcının seçimi korunur)."""
    proj = Path(explicit).expanduser().resolve() if explicit else ctx.projects_dir(root)
    proj.mkdir(parents=True, exist_ok=True)
    cfg = ctx._read_config()
    mine = not cfg.get("vault") or Path(cfg["vault"]).expanduser().resolve() == root
    if mine and (cfg.get("vault") != str(root) or cfg.get("projects") != str(proj)):
        cfg.update({"vault": str(root), "projects": str(proj)})
        f = ctx._config_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="")
    return proj


def _setup_dil(root: Path, kod: str, ad: str) -> None:
    """Seçilen dili kullanıcı yapılandırmasına yazar (`dil`, `dil_adi`); başka vault'un yapılandırmasına dokunmaz."""
    cfg = ctx._read_config()
    if cfg.get("vault") and Path(cfg["vault"]).expanduser().resolve() != root:
        return
    if cfg.get("dil") == kod and cfg.get("dil_adi") == ad and cfg.get("vault"):
        return
    cfg.update({"vault": str(root), "dil": kod, "dil_adi": ad})
    f = ctx._config_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="")


def _dil_coz(deger: str) -> tuple[str, str]:
    """`--dil` değeri: tr/en (ya da Türkçe/English) yerleşik dile, başka her şey kullanıcının yazdığı ada çözülür."""
    from .. import sihirbaz
    v = " ".join(deger.split())[:sihirbaz.DIL_ADI_EN_FAZLA]
    for kod, isim in sihirbaz.DILLER:
        if v.lower() in (kod, isim.lower(), {"tr": "turkce", "en": "ingilizce"}[kod]):
            return kod, isim
    return v, v


def _setup_sihirbaz(args, root: Path) -> Path | None:
    """Etkileşimli ilk kurulum (dil → işletim sistemi → varsayılanlar). Seçimleri `args`'a işler; vazgeçilirse None."""
    from .. import sihirbaz
    proj = None if args.no_projects else (
        Path(args.projects).expanduser().resolve() if args.projects else ctx.projects_dir(root))
    try:
        s = sihirbaz.calistir(root, proj)
    except sihirbaz.Iptal as e:
        print(sihirbaz.iptal_metni(e))
        return None
    root = _setup_target(str(s["vault"]))
    if s["projeler"] is not None and s["projeler"] != proj:
        args.projects = str(s["projeler"])
    args.no_vektor = not s["vektor"]
    args.no_gece = not s["gece"]
    args.no_openchamber = bool(s["tani"].get("openchamber") and not s["openchamber"])
    args.no_git = not s["git"]
    args.vcredist = bool(s.get("vcredist"))
    args.dil = s["dil"]
    args.dil_adi = s["dil_adi"]
    return root


def cmd_setup(args) -> int:
    from ..hosts import install
    from .. import sihirbaz
    root = _setup_target(args.path)
    if sihirbaz.gerekli(args, ctx._interactive_human()):
        root = _setup_sihirbaz(args, root)
        if root is None:
            return 1
    elif getattr(args, "dil", None):
        args.dil, args.dil_adi = _dil_coz(args.dil)
    was_existing_vault = vault.is_vault(root)
    from .. import cihaz as _cihaz
    _tanitildi = bool(_cihaz.kimlik().get("tanitildi"))  # kasadaki cihaz parçaları kurulmadan önce
    hosts = tuple(args.host) if args.host else install.HOSTS
    from .. import vcs
    pre = ctx._guard_pre(root)
    done = install.setup(root, hosts, python=args.python, dil=getattr(args, "dil", None),
                         dil_adi=getattr(args, "dil_adi", None))
    if getattr(args, "dil", None):
        _setup_dil(root, args.dil, args.dil_adi)
    index.catch_up(root, ctx.utcnow())
    git_line = "  git: kapalı (git kurulu değil)"
    if vcs.available() and not args.no_git:
        g = vcs.init(root, ctx.utcnow(), trusted=vcs.trust_except(vcs.ENGINE_WRITES, pre))
        git_line = f"  git: takip açık ({'yeni depo' if g['created'] else 'mevcut depo'}); yazımlar yerel commit olur, push yok"
    elif args.no_git:
        git_line = "  git: --no-git ile kapalı (`bellek git init` ile açılır)"
    # Git dosya kipini taşımaz: klonlanmış kasada günlük ve benzeri hassas dosyalar umask'la (0644) gelir.
    from .. import bakim
    sikilasan = bakim.tighten(root)
    print(f"taşınabilir vault hazır: {root}")
    _ev = os.environ.get("BELLEK_VAULT", "").strip()
    if _ev and Path(_ev).expanduser().resolve() != Path(root).resolve():
        # `setup` hedefini BELLEK_VAULT'tan almaz; öteki komutlar ise önce ona bakar: kurulan kasa "bulunamaz".
        print(f"  dikkat: BELLEK_VAULT başka bir yeri gösteriyor ({_ev}); öteki komutlar o yolu kullanır. Bu kasa "
              "için BELLEK_VAULT'u kaldırın ya da bu yola ayarlayın", file=sys.stderr)
    print(git_line)
    if sikilasan:
        print(f"  izinler: {len(sikilasan)} hassas dosya/dizin yalnız sahibine açıldı (git dosya kipini taşımaz)")
    if not args.no_projects:
        print(f"  projeler: {_setup_projects(root, args.projects)} (varsayılan proje çalışma klasörü)")
    if not getattr(args, "no_cihaz_parcalari", False):
        _cihaz_parcalari_geri(root, _tanitildi, getattr(args, "cihazdan", None))
    from ..hosts import skills_builtin
    print(f"  motor: {install.EMBED_DIR}/ · hostlar: {', '.join(hosts)} · skill: {', '.join(skills_builtin.SKILLS)}")
    print("  Bu klasörde `claude` ya da `opencode` açmak yeterli. Codex için /hooks ile güven onayı ver.")
    _kt = _katalog_oto_tazele(root)
    if _kt:
        print(f"  {_kt}")
    from .. import senkron as _senkron
    if _senkron.otomatik_etkin(root) and _senkron.list_remotes(root):
        _sy = sync.senkron_durum(root, ctx.utcnow())
        _son = (_sy.get("son") or {}).get("ts")
        print(f"  otomatik senkron: AÇIK (uzak {_sy.get('uzak')}) — oturum başında/sonunda kendiliğinden eşitlenir"
              + (f"; son: {_son}" if _son else "; ilk senkron oturum başında"))
    if "hermes" in hosts:
        print(f"  Hermes: eklenti {root}/.hermes/plugins/bellek — etkinleştirmek için ~/.hermes/plugins/ altına bağlayın.")
    if not getattr(args, "no_vektor", False) and os.environ.get("BELLEK_VEKTOR") != "0":
        from .. import vektor
        cur_v = vektor.installed_config()
        if not vektor.supported():  # Windows: kapsam dışı, hata değil (sayaç/commit yok)
            print("  vektör: bu platformda desteklenmiyor; arama sözcüksel")
        elif cur_v is not None:
            print(f"  vektör: zaten kurulu ({cur_v['python']}, cihaz {vektor.device_of(cur_v).upper()})")
        else:
            vnow = ctx.utcnow()
            from .. import vcredist
            if getattr(args, "vcredist", False) and vcredist.eksik():
                print("  Visual C++ çalışma kitaplığı kuruluyor (resmi Microsoft paketi; yönetici onayı istenebilir)…")
                vc = vcredist.kur()
                print("  Visual C++: " + (f"kuruldu ({vc['yol']})" if vc["ok"] else f"kurulamadı ({vc['neden']})"))
            vres = vektor.install(root, device="cpu", python=args.python, now=vnow, quiet=True)
            if vres["ok"]:
                print(f"  vektör: kuruldu ({vres['python']}, cihaz {vres['device'].upper()}); sunucu oturum başında açılır")
            else:
                audit.count(root, vnow, "failopen_total", where="setup:vektor",
                            stage=vres.get("stage", "?"), reason=vres["reason"][:120])
                if vcs.is_repo(root) and not args.no_git:
                    ctx._autocommit(root, vnow, "bellek: setup (vektör atlandı)")
                print(f"  vektör: kurulamadı ({vres['reason']}); arama sözcüksel kalır — tekrar: ./bellek vektor kur")
    # S-165: genel köprü yok; eski kurulumun girdileri temizlenir (BELLEK_KOPRU_TEMIZLE=0: testler gerçek HOME'a dokunmaz)
    eski_kopru = install.kopru_temizle() if os.environ.get("BELLEK_KOPRU_TEMIZLE") != "0" else []
    if eski_kopru:
        print(f"  eski genel köprü temizlendi: {len(eski_kopru)} dosya (bellek yalnız kasa klasöründe çalışır)")
    if not getattr(args, "no_gece", False):
        from .. import gece
        cur_g = gece.load_config()
        if cur_g is not None:
            be = f"cli ({cur_g['cli']})" if cur_g.get("cli") else f"uç nokta ({cur_g.get('base_host') or '?'})"
            print(f"  gece LLM: zaten kurulu ({be}, {cur_g.get('saat') or gece.DEFAULT_SAAT})")
        else:
            gnow = ctx.utcnow()
            import shutil as _sh
            from .. import llm as _llm
            if any(_sh.which(c) for c in _llm.CLI_BACKENDS):
                try:
                    # cli=None: `gece kur` ile aynı otomatik seçim (deneme çağrısı, reddedilen modelde claude'a geçiş).
                    gres = gece.install(root, now=gnow)
                except (gece.GeceError, OSError) as e:
                    audit.count(root, gnow, "failopen_total", where="setup:gece", error=str(e)[:120])
                    if vcs.is_repo(root) and not args.no_git:
                        ctx._autocommit(root, gnow, "bellek: setup (gece atlandı)")
                    print(f"  gece LLM: kurulamadı ({e}) — sonradan: ./bellek gece kur")
                else:
                    for w in gres.get("warnings") or ():
                        print(f"  gece LLM uyarı: {w}")
                    sch = f"systemd {gres['saat']}" if gres["scheduler"] == "systemd" else "zamanlayıcı yok (elle)"
                    be = ("yedek zinciri: " + " → ".join(gres["zincir"])) if gres.get("zincir") else f"cli: {gres['cli']}"
                    print(f"  gece LLM: kuruldu ({be}, {sch}) — kapatmak: ./bellek gece kaldir")
            else:
                print("  gece LLM: giriş yapılmış OpenCode veya Claude Code bulunamadı — sonradan: ./bellek gece kur (veya --base URL)")
    if getattr(args, "no_openchamber", False):
        from .. import openchamber
        try:
            openchamber.tercih_kaydet(False)
        except OSError:
            print("bellek: --no-openchamber tercihi kaydedilemedi; yalnız bu kurulumda atlandı", file=sys.stderr)
    else:
        from .. import openchamber
        if openchamber.ek_var_mi():
            onow = ctx.utcnow()
            try:
                ores = openchamber.oto_kur(now=onow)
            except OSError as e:
                ores = {"ok": False, "neden": f"yazma hatası ({type(e).__name__}); dosyaya dokunulmadı", "yazilan": {},
                        "bekleyen": [], "kullanici": [], "yedekler": []}
            if not ores["ok"]:
                audit.count(root, onow, "failopen_total", where="setup:openchamber", reason=(ores.get("neden") or "")[:120])
                if vcs.is_repo(root) and not args.no_git:
                    ctx._autocommit(root, onow, "bellek: setup (openchamber atlandı)")
            if not ores.get("yok") and not ores.get("ek_yok"):  # OpenChamber/OpenCode yoksa sessiz: sonradan kurulursa oturum başı kancası yakalar
                metin = openchamber.oto_metin(ores)
                if metin:
                    print("  " + metin + (f" (yedek: {', '.join(ores['yedekler'])})" if ores.get("yedekler") else ""))
    from .. import servis_paketi
    _sp = servis_paketi.tamamla(root)
    if _sp["satir"]:
        print("  " + _sp["satir"])
    # S-158: yeni kasada otonom mod varsayılan açık (tek dokunuşluk işler); var olan kasanın seçimi değişmez.
    oto = getattr(args, "otonom", None) or (None if was_existing_vault else "dugme")
    if oto and oto != "kapali":
        _setup_otonom(root, oto, was_existing_vault)
    if args.json:
        print(json.dumps(done, ensure_ascii=False, indent=2))
    return 0


def _setup_otonom(root: Path, deger: str, was_existing_vault: bool) -> None:
    """S-150 `setup --otonom`: yeni kasada (ilk kurulum, kullanıcı isteğiyle) ya da kullanıcının kendi terminalinde modu
    açar. Var olan kasada ajan oturumundan açılmaz: korumalı ayarı kurulum yeniden çalıştırılarak gevşetmek olurdu."""
    from .. import otonom
    deger = otonom.DUGME  # S-166: eski `pin` seçimi tek dokunuş sayılır; PIN düzeyi her zaman sorulur
    if was_existing_vault and not ctx._interactive_human():
        print("  otonom mod: var olan kasada kurulumdan açılmaz; ./bellek otonom ac")
        return
    try:
        otonom.kaydet(root, ctx.utcnow(), deger, "kurulumda açıldı")
    except (OSError, ValueError, otonom.OtonomError) as e:
        print(f"  otonom mod: açılamadı ({e}) — sonradan: ./bellek otonom ac")
        return
    print(f"  otonom mod: AÇIK ({otonom.ADLAR[deger]} sorulmadan yapılır) — kapatmak: ./bellek otonom kapat")


def cmd_install(args) -> int:
    from ..hosts import install
    from .. import vcs
    root = ctx.find_vault(args.vault)
    pre = ctx._guard_pre(root)
    host_writes = (*sorted(vcs.HOST_SET), *vcs.HOST_KEY_FILES)
    if args.refresh:
        hosts = list(args.host) if args.host else install.installed_hosts(root)
        done = install.refresh_hosts(root, hosts)
        # Tazeleme bu motorun şablonlarıdır; politikanın eksik varsayılan korumaları da bu motorundur
        # (`bellek update` bunu YENİ motorla çalıştırır).
        if vault.ensure_policy(root)["added"]:
            done.append(str(root / vcs.POLICY_FILE))
        if vcs.is_repo(root) and vcs.ensure_ignores(root):  # `*.bak.*` vb. eksik dışlama satırları
            done.append(str(root / ".gitignore"))
        if vcs.is_repo(root) and vcs.ensure_attributes(root):  # `log/*.jsonl merge=union` (S-59)
            done.append(str(root / ".gitattributes"))
        # seed=False: `update`'i yürüten motor taban kaydını bilmiyorsa (0.7.0 öncesi) kayıt burada doğmaz;
        # yoksa o motorun ardından attığı motor commit'i "motor dışı" sayılırdı (vcs._sync_locked).
        ctx._engine_commit(root, ctx.utcnow(), "bellek: host dosyaları tazelendi", pre,
                       (*host_writes, vcs.POLICY_FILE, vcs.LAUNCHER_FILE, *vcs.SKILL_WRITES), seed=False)
        if args.json:
            print(json.dumps(done, ensure_ascii=False))
        else:
            print(f"kontrol edildi: {', '.join(hosts) or 'kurulu host yok'} · değişen {len(done)} dosya")
        return 0
    if not args.host:
        print("bellek install: --host ya da --refresh gerekli", file=sys.stderr)
        return 2
    eski = [h for h in args.host if h in install.KALDIRILAN_HOSTLAR]
    if eski:
        print(f"bellek install: {', '.join(eski)} desteği 0.106.0'da kaldırıldı, atlandı (Codex ve Hermes sürüyor)",
              file=sys.stderr)
        args.host = [h for h in args.host if h not in install.KALDIRILAN_HOSTLAR]
        if not args.host:
            return 0
    for h in args.host:
        for p in install.install(h, root, uninstall=args.uninstall, portable=args.portable):
            print(("kaldırıldı" if args.uninstall else "kuruldu") + f": {h} → {p}")
    if "codex" in args.host and not args.uninstall:
        print("not: Codex kanca dosyası değişince Codex içinde /hooks ile güven onayı gerekir")
    ctx._engine_commit(root, ctx.utcnow(), f"bellek: install {' '.join(args.host)}" + (" --uninstall" if args.uninstall else ""),
                   pre, host_writes)
    return 0
