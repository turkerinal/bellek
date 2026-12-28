"""Vektör araması ve sunucusu."""

from __future__ import annotations

import os
import sys

from . import context as ctx
from .. import _io, index


def _vcredist_hazirla(izin: bool, sor=input) -> bool:
    """Windows'ta vektör için VC++ çalışma kitaplığı. Eksik değilse True. Eksikse: `--vcredist` verildiyse ya da
    etkileşimli kullanıcı onaylarsa resmi Microsoft paketini kurar (yönetici onayı penceresi açılır). Ajan/terminalsiz
    yolda sormaz; False döner ve neden yazılır (kurulum ~450 MB indirmeden önce durur)."""
    from .. import vcredist
    if not vcredist.eksik():
        return True
    if not izin and ctx._interactive_human():
        try:
            c = sor("bellek vektor: Microsoft Visual C++ çalışma kitaplığı eksik (vektör araması için gerekli). "
                    "Resmi Microsoft paketi kurulsun mu? Yönetici onayı istenir. [E/h]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            c = "h"
        izin = c in ("", "e", "evet", "y", "yes")
    if not izin:
        print(f"bellek vektor: {vcredist.NEDEN}", file=sys.stderr)
        return False
    print("bellek vektor: Microsoft Visual C++ çalışma kitaplığı kuruluyor (resmi paket, imza denetimli)…", file=sys.stderr)
    r = vcredist.kur()
    if not r["ok"]:
        print(f"bellek vektor: Visual C++ kitaplığı kurulamadı ({r['neden']}); arama sözcüksel kalır", file=sys.stderr)
        return False
    print(f"bellek vektor: Visual C++ kitaplığı hazır ({r['yol']})", file=sys.stderr)
    return True


def cmd_vektor(args) -> int:
    from .. import vektor
    root = ctx.find_vault(args.vault)
    if args.op == "serve":
        import importlib.util
        # Sunucuyu motor, `vektor kur`un sanal ortam Python'uyla başlatır; sistem Python'unda gömme paketleri yoktur.
        # Elle çalıştırılınca iç hata kaydı değil, yol gösteren ileti.
        eksik = [m for m in ("numpy", "fastembed") if importlib.util.find_spec(m) is None]
        if eksik:
            print(f"bellek vektor serve: {', '.join(eksik)} bu Python'da yok. Sunucuyu arama kendiliğinden açar; "
                  "kurulu değilse önce `bellek vektor kur`, durum için `bellek vektor durum`", file=sys.stderr)
            return 1
        from .. import vektor_sunucu
        index.catch_up(root, ctx.utcnow(), refresh_sources=False)
        return vektor_sunucu.serve(root, idle_s=vektor.idle_for(root), device=vektor.device_of(vektor.load_config()))
    if args.op == "kapat":
        r = vektor.request(root, {"op": "quit"}, 2.0)
        ctx._out(args, {"stopped": r is not None}, "sunucu kapatıldı" if r else "çalışan sunucu yok")
        return 0
    if args.op == "durum":
        cfg = vektor.load_config()
        st = vektor.request(root, {"op": "stat"}, 2.0) if cfg else None
        d = {"enabled": cfg is not None, "config": str(vektor.config_path()), "env_off": os.environ.get("BELLEK_VEKTOR") == "0",
             "server": st, "socket": str(vektor.endpoint_path(root) if vektor.tcp_mode() else vektor.socket_path(root)),
             "transport": "tcp-loopback" if vektor.tcp_mode() else "unix", "model": vektor.MODEL_ID}
        d["temp_vault"] = vektor.is_temp_vault(root)
        d["supported"] = vektor.supported()
        if not d["supported"]:
            txt = "vektör: bu platformda desteklenmiyor; arama sözcüksel"
        elif cfg is None:
            txt = "vektör araması kapalı (kurmak için: bellek vektor kur)"
        elif st is None and not vektor.enabled(root):
            txt = "vektör araması bu vault için kapalı: geçici dizinde (deneme/test kasası); açmak için BELLEK_VEKTOR=1"
        elif st is None:
            txt = "vektör araması açık; sunucu çalışmıyor (ilk aramada ya da oturum başında kendiliğinden açılır)"
        else:
            m = st.get("mem_mb") if isinstance(st.get("mem_mb"), dict) else {}
            want, got = vektor.device_of(cfg), st.get("device", "cpu")
            dev = got.upper() if got == want else f"{got.upper()} (ayarda {want.upper()}; GPU açılamadı, günlük: {vektor.log_path(root)})"
            idle = st.get("idle_s")
            idle_txt = f", boşta {idle / 60:.0f} dk sonra kapanır" if isinstance(idle, (int, float)) else ""
            txt = (f"vektör araması açık; sunucu pid {st.get('pid')}, cihaz {dev}, {st.get('count')} kayıt, "
                   f"RAM {m.get('VmRSS')} MB (tepe {m.get('VmHWM')} MB){idle_txt}")
        ctx._out(args, d, txt)
        return 0
    if args.op == "kaldir":
        vektor.request(root, {"op": "quit"}, 2.0)
        removed = []
        for pth in (vektor.config_path(), root / ".index" / "vektor.db"):
            if pth.exists():
                pth.unlink()
                removed.append(str(pth))
        for d in (vektor.data_dir(), vektor.model_cache_dir()):
            if d.exists():
                _io.rmtree(d)
                removed.append(str(d))
        ctx._out(args, {"removed": removed}, "kaldırıldı:\n" + "\n".join(removed) if removed else "kurulu değil")
        return 0
    # kur: sanal ortam + fastembed + model indirme + ayar. Sistem Python'una paket kurulmaz.
    print(f"bellek vektor: model {vektor.MODEL_REPO} ({vektor.MODEL_FILE}, ~219 MB) Gemma lisansıyla gelir: "
          "https://ai.google.dev/gemma/terms", file=sys.stderr)
    device = "cuda" if args.gpu else "cpu"
    if args.gpu:
        print("bellek vektor: GPU (NVIDIA, CUDA 13): onnxruntime-gpu ve CUDA/cuDNN kitaplıkları sanal ortama iner "
              "(~2,4 GB); sunucu ~0,5 GB daha fazla RAM tutar.", file=sys.stderr)
    if not _vcredist_hazirla(getattr(args, "vcredist", False)):
        return 1
    res = vektor.install(root, device=device, python=args.python, now=ctx.utcnow(), quiet=False)
    if not res["ok"]:
        print(f"bellek vektor: kurulum adımı başarısız ({res['reason']}); ayar yazılmadı, arama sözcüksel kalır",
              file=sys.stderr)
        return 1
    got = res["device"]
    if args.gpu and got != "cuda":
        print("bellek vektor: GPU paketleri kuruldu ama CUDA sağlayıcısı açılmadı (sürücü/kart?); CPU ile devam. "
              "CPU'ya temiz dönmek için: bellek vektor kur", file=sys.stderr)
    ctx._out(args, res["config"], f"vektör araması kuruldu ({res['python']}, cihaz {got.upper()}); sunucu arka planda açılıyor")
    return 0
