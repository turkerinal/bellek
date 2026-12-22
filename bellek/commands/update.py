"""Motor güncellemesi ve geri alma."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import context as ctx
from .. import extra, vault
from ..locking import LockBusy
from .commit import _policy_report


def _record_version(root: Path, res: dict) -> str:
    """Güncellemeden sonra sürüm kaydını yazar (anahtar: entity=bellek, attribute=sürüm).

    Kaynağı VERSION dosyası olduğu için her güncelleme önceki sürüm kaydını bayatlatır; yeni kaydı
    burada yazmak hem bayat kaynak uyarısını hem de ajanların eski sürümü söylemesini önler.
    Anahtarlı yazım önceki sürüm kaydını kendiliğinden geçersiz kılar. Yazım başarısızsa güncelleme
    bozulmaz; sonuç kodu raporlanır."""
    from ..hosts import install
    ver = res["available"]
    dr = vault.Draft(kind="fact", scope="global", entity="bellek", attribute="sürüm", authored_by="agent",
                     text=f"bellek'in güncel sürümü {ver} (çalışan motor .bellek/motor; geliştirme kaynağı "
                          f"{res['source']}); önceki sürüm {res['current']}.",
                     source={"type": "file", "ref": f"{install.EMBED_DIR}/VERSION", "quote": ver},
                     extra={"tags": ["bellek", "guncel", "surum", "versiyon"]})
    now = ctx.utcnow()
    try:
        out = vault.write_retry(root, [dr], now=now, turn_id=f"update-{now}", session="")
    except LockBusy:
        return "rejected: lock_busy"
    r = out[0]
    return f"{r.status}: {r.id or '-'}" + (f" ({r.reason})" if r.reason else "")


def _update_openchamber(root: Path) -> str:
    """S-123: güncellemeden sonra önerilen OpenChamber ayarlarını YENİ motorla kurar (eski süreç eski modülü
    tutuyor olabilir). Arıza güncellemeyi bozmaz; ayrıca sonraki oturum başı kancası yeniden dener."""
    from .. import openchamber
    if openchamber.otomatik_kapali():
        return ""
    import subprocess
    from ..senkron import _launcher
    motor = root / ".bellek" / "motor" / "bin" / "bellek"  # güncellemenin yeni yazdığı gömülü motor
    launcher = [sys.executable, str(motor)] if motor.is_file() else _launcher()
    try:
        r = subprocess.run([*launcher, "openchamber", "--oto", "--json", "--vault", str(root)], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL, cwd=str(root))
        res = json.loads(r.stdout)
        if res.get("ek_yok") or res.get("kapali"):
            return ""
        return openchamber.oto_metin(res)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return f"OpenChamber: atlandı ({type(e).__name__}); sonraki oturum başında yeniden denenir"


def _update_ortak(root: Path) -> str:
    """Güncellemeden sonra ortak MCP/skill eşitlemesini YENİ motorla çalıştırır: köprü ve başlık yardımcısı
    komutları yeni motorun yolunu gösterir."""
    if os.environ.get("BELLEK_ORTAK", "").strip() == "0":
        return ""
    import subprocess
    from ..senkron import _launcher
    motor = root / ".bellek" / "motor" / "bin" / "bellek"
    launcher = [sys.executable, str(motor)] if motor.is_file() else _launcher()
    try:
        r = subprocess.run([*launcher, "ortak", "--uygula", "--json", "--vault", str(root)], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=180, stdin=subprocess.DEVNULL, cwd=str(root))
        d = json.loads(r.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return f"ortak MCP/skill: atlandı ({type(e).__name__}); sonraki gece turunda yeniden denenir"
    if not d.get("eklenen") and not d.get("hatalar"):
        return ""
    return f"ortak MCP/skill: {len(d.get('eklenen') or [])} eklendi" + (f", HATA: {d['hatalar'][0]}" if d.get("hatalar") else "")


def _katalog_oto_tazele(root: Path) -> str:
    """Kurulum ve sürüm güncellemesinde ek paket kataloğunu kendiliğinden çeker (0.95.0). Ağ yoksa önbellekten
    sürer ve bunu söyler; hiçbir zaman komutu düşürmez. `BELLEK_GUNCELLEME=0` / `BELLEK_EXTRA=0` kapatır."""
    from .. import guncelleme
    if os.environ.get("BELLEK_EXTRA", "").strip() == "0" or not guncelleme.ayar()["kontrol"]:
        return ""
    try:
        d = extra.hazirla(root, ctx.utcnow(), max_yas_saat=0)
    except Exception:  # noqa: BLE001
        return ""
    if d.get("tazelendi"):
        return "ek paket kataloğu güncellendi"
    return "ek paket kataloğu: " + (extra.onbellek_notu(d) or "ağ yok, katalog çekilemedi")


def _servis_tamamla(root: Path) -> str:
    """Kendiliğinden kurulan servis paketi (S-182). YENİ gömülü motorla çalışır: sabit sürüm ondadır."""
    import subprocess
    from ..hosts import install
    try:
        r = subprocess.run([sys.executable, str(root / install.EMBED_DIR / "bin" / "bellek"), "extra", "tamamla", "--json",
                            "--vault", str(root)], capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=300, stdin=subprocess.DEVNULL)
        return str(json.loads(r.stdout).get("satir") or "")
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return ""  # eski motora dönülmüş olabilir ya da süre doldu; sonraki `update kontrol` yeniden dener


def cmd_update(args) -> int:
    from ..hosts import install
    from .. import vcs
    from .sync import alt_islem, cmd_guncelleme
    rc = alt_islem(args, "update", cmd_guncelleme, ("source", "check"), {"depo": "ac"})
    if rc is not None:
        return rc
    root = ctx.find_vault(args.vault)
    if not args.check:
        # Çok cihazlı kasa (P3): motoru yalnız yönetici günceller; uydu yeni motoru senkronla alır (.bellek/motor
        # kasada izlenir). `--check` salt okunurdur, her cihazda çalışır. Yönetici seçilmemişse bugünkü gibi.
        from .. import tekil
        tk = tekil.karar(root, "update", ctx.utcnow())
        if not tk["izin"]:
            res = {"status": "uydu", "rol": tk["rol"], "neden": tk["neden"]}
            ctx._out(args, res, f"bellek update: atlandı — {tk['neden']}; yeni motor senkronla gelir")
            return 1
    pre = [] if args.check else ctx._guard_pre(root)
    res = install.update(root, Path(args.source).expanduser() if args.source else None, check_only=args.check)
    if res["status"] == "updated":
        if res["current"] != res["available"]:
            res["version_record"] = _record_version(root, res)
        # Motor, kanca dosyaları ve (yeni motorun `install --refresh`'i tamamladıysa) politika bu komutun
        # kendi yazımıdır; komuttan önce zaten şüpheli olan yol güvenilmez, tur sonu uyarısında kalır.
        # Kaynak (`SOURCE`, bu vault'ta `.bellek/kaynak`) kapıda korunmaz: geliştirme dizinidir. Ajan oturumundan
        # çalışan güncelleme engellenmez (geliştirme akışı budur) ama commit iletisinde görünür: `git log`
        # motoru kimin değiştirdiğini ayırt eder.
        who = (" (kendiliğinden)" if os.environ.get("BELLEK_OTO_GUNCELLEME") == "1" else
               "" if ctx._interactive_human() else " (ajan oturumundan)")
        ctx._engine_commit(root, ctx.utcnow(), f"bellek: motor {res['current']} → {res['available']}{who}", pre,
                       vcs.ENGINE_WRITES)  # 0.55.1'den beri vault kökü başlatıcısı da tazelenir
        res["policy"] = _policy_report(root)
        res["openchamber"] = _update_openchamber(root)
        res["ortak"] = _update_ortak(root)
        res["katalog"] = _katalog_oto_tazele(root)
        res["servis"] = _servis_tamamla(root)
    hosts_line = ""
    if res.get("refreshed") is not None:
        n = len(res["refreshed"])
        hosts_line = f"\n  host dosyaları: {n} dosya değişti" if n else "\n  host dosyaları: değişiklik yok (dokunulmadı)"
    if res.get("version_record"):
        hosts_line += f"\n  sürüm kaydı: {res['version_record']}"
    if res.get("policy"):
        hosts_line += f"\n  politika: {res['policy']}"
    if res.get("openchamber"):
        hosts_line += f"\n  {res['openchamber']}"
    if res.get("ortak"):
        hosts_line += f"\n  {res['ortak']}"
    if res.get("katalog"):
        hosts_line += f"\n  {res['katalog']}"
    if res.get("servis"):
        hosts_line += f"\n  {res['servis']}"
    ctx._out(args, res, f"{res['status']}: {res['current']} → {res['available']} ({res['source']})" + hosts_line + (f"\n{res['error']}" if res.get("error") else ""))
    return 0 if res["status"] in ("updated", "up_to_date", "available") else 1


def cmd_rollback(args) -> int:
    from .. import vcs
    from ..hosts import install
    root = ctx.find_vault(args.vault)
    pre = ctx._guard_pre(root)
    res = install.rollback(root)
    # Önceki motor (`.bellek/motor.prev`) git'te izlenmez; ajan onu Bash ile değiştirip geri alma
    # yaptırabilir. Bu yüzden geri alınan motor yalnız etkileşimli terminalde kendiliğinden işlenir;
    # ajan oturumunda tur sonu uyarısı + `bellek commit --onayla .bellek/motor` (kullanıcı) gerekir.
    if vcs.is_repo(root):
        if ctx._interactive_human():
            res["commit"] = ctx._engine_commit(root, ctx.utcnow(), f"bellek: motor geri alındı → {res['version']}", pre,
                                           (vcs.MOTOR_DIR,))
        else:
            res["note"] = "geri alınan motor commit edilmedi; kullanıcı terminalden `bellek commit --onayla .bellek/motor`"
    ctx._out(args, res)
    return 0
