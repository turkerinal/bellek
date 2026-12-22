"""Gizlilik tarama ve düzeltme komutları."""

from __future__ import annotations

import sys

from . import context as ctx


def cmd_gizlilik(args) -> int:
    """Push öncesi gizlilik denetimi (salt okunur): git'te izlenen sır, mutlak ev yolu, e-posta."""
    from .. import gizlilik, vcs
    path_arg = getattr(args, "path", None)
    if path_arg is not None:
        if getattr(args, "vault", None):
            print("gizlilik: --path ve --vault birlikte kullanılamaz", file=sys.stderr)
            return 2
        try:
            root = gizlilik.resolve_repo(path_arg)
        except gizlilik.GizlilikError as e:
            print(f"gizlilik: {e}", file=sys.stderr)
            return 2
    else:
        root = ctx.find_vault(args.vault)
        if not vcs.is_repo(root):
            print(f"gizlilik: git deposu değil: {gizlilik.root_label(root)}", file=sys.stderr)
            return 2
    if getattr(args, "temizle", False):
        from .. import senkron
        want_remote = (args.gonderilecek or None) if getattr(args, "gonderilecek", None) is not None else None
        try:
            remote = (gizlilik.resolve_remote(root, want_remote) if path_arg is not None
                      else senkron.resolve_remote(root, want_remote))
            res = gizlilik.temizle(root, remote=remote)
        except (gizlilik.GizlilikError, senkron.SyncError) as e:
            print(f"gizlilik: {e}", file=sys.stderr)
            return 2
        sc = res["scan"]["scanned"]
        lines = [
            f"gizlilik --temizle: {'TEMİZ' if res['ok'] else 'SORUN'}"
            f" · depo: {res['root']} · aralık: {res['range']}"
            f" · yeniden yazılan commit: {res['rewritten_commits']}"
        ]
        if res["backup_branch"]:
            lines.append(
                f"yedek dal: {res['backup_branch']} (onaylayınca silmek için: git branch -D {res['backup_branch']})"
            )
        if res["redacted"]:
            lines.append(f"maskelenen konumlar: {len(res['redacted'])} — değer yazılmaz, yalnız konum:")
            lines += [f"  {s['path']}:{s['line']} ({s['pattern']})" for s in res["redacted"]]
        else:
            lines.append("maskelenecek log/*.jsonl eşleşmesi bulunamadı.")
        lines.append(
            f"yeniden tarama: {'TEMİZ' if res['scan']['ok'] else 'SORUN'}"
            f" · {sc['blobs']} blob / {sc['objects']} nesne / {sc['bytes'] // 1024} KiB"
            + (f" (KISMİ: {gizlilik.kismi_neden(res['scan'])})" if sc["truncated"] else "")
        )
        if gizlilik.onarim(res["scan"]):
            lines.append(gizlilik.onarim(res["scan"]))
        if res["scan"]["secrets"]:
            lines.append(f"kalan gizli bilgi: {len(res['scan']['secrets'])} — değer yazılmaz, yalnız konum:")
            lines += [
                f"  {s['path']}:{s['line']} ({s['pattern']})" if s["line"] else f"  {s['path']} ({s['pattern']})"
                for s in res["scan"]["secrets"]
            ]
        ctx._out(args, res, "\n".join(lines))
        if res["scan"]["secrets"]:
            return 1
        return 2 if sc["truncated"] else 0
    remote = None
    if getattr(args, "gonderilecek", None) is not None:
        # Vault'ta senkronun kendi çözücüsü (iletisi `bellek git remote`'a yönlendirir); başka depoda genel çözücü.
        from .. import senkron
        try:
            remote = (gizlilik.resolve_remote(root, args.gonderilecek or None) if path_arg is not None
                      else senkron.resolve_remote(root, args.gonderilecek or None))
        except (gizlilik.GizlilikError, senkron.SyncError) as e:
            print(f"gizlilik: {e}", file=sys.stderr)
            return 2
    # S-125: vault'un kendisi private olduğu (çevrimdışı, son doğrulamadan) biliniyorsa kişisel bilgi taraması
    # atlanır; --path ile verilen öteki depolar (yayına gidebilir) her zaman tam taranır. Sır taraması hep yapılır.
    priv = None
    if path_arg is None:
        from .. import senkron
        priv = senkron.private_dogrulama(root, ctx.utcnow())
    rep = gizlilik.push_check(root, remote=remote, kisisel=priv is None)
    if not rep["repo"]:
        print(f"gizlilik: git deposu değil: {rep.get('root') or gizlilik.root_label(root)}", file=sys.stderr)
        return 2
    sc = rep["scanned"]
    # Private vault'ta tam geçmiş tavanı aşıldıysa: uzağa gönderilmiş geçmiş gönderim anında tarandı; henüz
    # gönderilmemiş nesneler (pushgate'in kapsamı) burada tam taranır. Temizse rapor TEMİZ sayılır.
    ek = None
    if priv is not None and sc["truncated"] and remote is None and not rep["secrets"]:
        from .. import senkron
        try:
            rem = senkron.resolve_remote(root, None)
            ek = gizlilik.push_check(root, remote=rem, kisisel=False)
            ek["uzak"] = rem
        except (senkron.SyncError, gizlilik.GizlilikError, OSError) as e:
            ek = {"ok": False, "error": str(e)[:160], "secrets": [], "scanned": {"truncated": True}}
        rep["gonderilecek"] = ek
    # Kayıp nesne ya da git hatası tavan değildir: gönderilecek kısım temiz olsa da rapor TEMİZ olmaz (S-186).
    ok = rep["ok"] or (ek is not None and ek.get("ok") and not ek.get("secrets") and not rep.get("kismi_neden"))
    label = rep.get("root") or gizlilik.root_label(root)
    lines = [f"gizlilik: {'TEMİZ' if ok else 'SORUN'}"
             + f" · depo: {label}"
             + (f" · kapsam: {rep['kapsam']}" if rep.get("kapsam") else "")
             + f" · {sc['blobs']} blob / {sc['objects']} nesne / {sc['bytes'] // 1024} KiB"
             + (f" (KISMİ: {gizlilik.kismi_neden(rep)})" if sc["truncated"] else "")]
    if gizlilik.onarim(rep):
        lines.append(gizlilik.onarim(rep))
    if ek is not None:
        esc = ek.get("scanned") or {}
        lines.append(f"gönderilecek nesneler ({ek.get('uzak') or '-'}): "
                     + (f"{'TEMİZ' if ek.get('ok') else 'SORUN'} · {esc.get('blobs', 0)} blob"
                        + (" (KISMİ)" if esc.get("truncated") else "") if not ek.get("error") else f"taranamadı: {ek['error']}")
                     + " — gönderilmiş geçmiş gönderim anında tarandı")
    secrets = rep["secrets"] + [s for s in (ek or {}).get("secrets") or () if s not in rep["secrets"]]
    if secrets:
        lines.append(f"gizli bilgi: {len(secrets)} — değer yazılmaz, yalnız konum:")
        lines += [f"  {s['path']}:{s['line']} ({s['pattern']})" if s["line"] else f"  {s['path']} ({s['pattern']})"
                  for s in secrets]
        lines.append("Push ETME: sır git geçmişinden silinmeden klonda ve uzak kopyada kalır.")
    else:
        lines.append("sır taraması: bulgu yok")
    if (rep.get("sir_serbest") or {}).get("nesne"):
        lines.append(f"cihaz-yedek/: {rep['sir_serbest']['nesne']} nesne bilerek taranmadı (cihaz parçaları kasada "
                     "düz durur, S-134; kasa yalnız gizli depoya gider)")
    if priv is not None:
        rep["kisisel_not"] = f"atlandı: private depo {priv['slug']} (doğrulama {str(priv['ts'])[:10]})"
        lines.append(f"kişisel bilgi taraması (ev yolu, e-posta) ATLANDI — private depo {priv['slug']} "
                     f"(doğrulama {str(priv['ts'])[:10]}); yalnız halka açık depolar taranır")
    else:
        lines.append(f"mutlak ev yolu: {rep['abs_paths']}")
        lines += [f"  {e['path']}:{e['line']}" for e in rep["abs_examples"]]
        lines.append(f"e-posta: {rep['emails']}")
        lines += [f"  {e['path']}:{e['line']}" for e in rep["email_examples"]]
    ctx._out(args, rep, "\n".join(lines))
    if secrets:
        return 1
    return 0 if ok else 2 if sc["truncated"] else 0
