"""Sağlık, hata, ders ve karar denetimleri."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from . import context as ctx
from .. import doctor, vault


def cmd_doctor(args) -> int:
    root = ctx.find_vault(args.vault)
    if args.adopt:
        return _doctor_adopt(args, root)
    rep = doctor.check(root, ctx.utcnow(), fix_safe=args.fix_safe)
    lines = [("TAMAM" if rep.get("ok") else "SORUN") + f" · kayıt {rep['info'].get('notes')} · aktif {rep['info'].get('active', '?')} · belge {rep['info'].get('docs', 0)}"
             + (f" · unutulmuş {rep['info']['forgotten']}" if rep['info'].get('forgotten') else "")]
    den = rep["info"].get("denetle")
    if isinstance(den, dict):
        kayip = f", kanıt kayıp {den['ders_kanit_kayip']}" if den.get("ders_kanit_kayip") else ""
        lines.append(
            f"BİLGİ: denetim · ders kanıtsız {den.get('ders_kanitsiz', 0)}{kayip} · "
            f"karar şüphe {den.get('karar_suphe', 0)} (`bellek ders denetle`, `bellek karar denetle`)"
        )
    from .. import otonom
    oto = otonom.ayar(root)
    if oto:
        rep["info"]["otonom"] = oto
        lines.append(f"BİLGİ: otonom mod AÇIK · {otonom.ADLAR[oto]} sorulmadan yapılır (`bellek otonom durum`, "
                     "kapatmak: `bellek otonom kapat`)")
    lines += [f"HATA: {e}" for e in rep["errors"]] + [f"UYARI: {w}" for w in rep["warnings"]]
    ctx._out(args, rep, "\n".join(lines))
    return 0 if rep.get("ok") else 1


def _doctor_adopt(args, root: Path) -> int:
    # Benimseme bir kullanıcı kararıdır: ajanın kabuğu (tty yok / CLAUDECODE) Bash ile bıraktığı notu
    # kendi kendine meşrulaştıramasın (authored_by=user ile aynı çıta).
    if not ctx._interactive_human():
        print("bellek: --adopt yalnız etkileşimli terminalden (kullanıcı) çalışır; ajan oturumundan reddedildi",
              file=sys.stderr)
        return 1
    now = ctx.utcnow()
    res = doctor.adopt(root, args.adopt, now)
    if any(r["adopted"] for r in res):
        ctx._autocommit(root, now, f"bellek: benimsendi {' '.join(r['id'] for r in res if r['adopted'])}")
    ctx._out(args, res, "\n".join(f"{'BENİMSENDİ' if r['adopted'] else 'REDDEDİLDİ'} {r['id']}"
                              + ("" if r["adopted"] else f": {r['reason']}") for r in res))
    return 0 if all(r["adopted"] for r in res) else 1


def cmd_hata(args) -> int:
    """S-100: bellek'in kendi iç hataları (yerel, git dışı). `bildir` taslak ve bağlantı basar; issue'yu kullanıcı açar."""
    from .. import hatarapor
    root = ctx.find_vault(args.vault)
    if not vault.is_vault(root):
        print(f"bellek hata: vault değil: {root}", file=sys.stderr)
        return 2
    try:
        return _hata_op(args, root, hatarapor)
    except hatarapor.HataBulunamadi as e:
        print(f"bellek hata: {e}", file=sys.stderr)
        return 1


def _hata_op(args, root: Path, hatarapor) -> int:
    op, hid = args.op, args.id
    if op != "liste" and not hid:
        print(f"bellek hata {op}: hata kimliği gerekli (`bellek hata` listeler)", file=sys.stderr)
        return 2
    if op == "liste":
        rows = hatarapor.liste(root)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
            return 0
        if not rows:
            print("bellek hata: kayıtlı iç hata yok")
            return 0
        for r in rows:
            print(f"{r['id']}  {r.get('durum', 'acik'):7}  {r.get('sayi', 1)}x  {r.get('son', '')[:16]}  "
                  f"{r.get('tur')} @ {r.get('yer')}")
        return 0
    from .. import uyari
    if op == "cozuldu" and uyari.is_anahtar(hid):
        now = ctx.utcnow()
        try:
            n = uyari.kapat(root, now, hid, args.kanit)
        except ValueError as e:
            print(f"bellek hata cozuldu: {e}", file=sys.stderr)
            return 2
        ctx._autocommit(root, now, f"bellek: uyarı kanıtla kapandı: {hid}")
        ctx._out(args, {"uyari": hid, "olay": n},
             f"bellek hata: {hid} kapatıldı ({n} olay; yeni olay uyarıyı yeniden açar, geçmiş silinmedi)")
        return 0
    if op == "cozuldu":
        r = hatarapor.durum_ata(root, hid, "cozuldu")
        if args.json:
            print(json.dumps(r, ensure_ascii=False, indent=1))
        else:
            print(f"bellek hata: {r['id']} çözüldü olarak işaretlendi (yeniden çıkarsa açılır)")
        return 0
    r = hatarapor.goruldu(root, hid)  # açılan kayıt sonraki tura yeniden duyurulmaz
    baslik, govde = hatarapor.taslak(r, root)
    if op == "goster":
        if args.json:
            print(json.dumps({"title": baslik, "body": govde, **r}, ensure_ascii=False, indent=1))
        else:
            print(baslik + "\n\n" + govde)
        return 0
    # bildir
    from .. import github
    var = None if args.cevrimdisi else github.mevcut_issue(r["id"])
    url = github.issue_url(baslik, govde)
    if args.json:
        print(json.dumps({"title": baslik, "body": govde, "url": url, "existing": var}, ensure_ascii=False, indent=1))
        return 0
    print("--- issue taslağı (gönderilmedi; kişisel bilgi temizlendi, yine de göz atın) ---")
    print(baslik + "\n\n" + govde)
    print("---")
    if var:
        print(f"Bu hata zaten bildirilmiş: {var}\nYeni issue yerine oraya 👍 ya da kısa bir yorum ekleyin.")
    else:
        print(f"Bildirmek için bağlantıyı açıp \"Submit new issue\"a basın (GitHub hesabı gerekir):\n{url}")
    return 0


def cmd_ders(args) -> int:
    """Salt okunur ders ↔ kanıt denetimi (`bellek ders denetle`). `notes/` altına asla yazmaz."""
    from .. import denetle
    root = ctx.find_vault(args.vault)
    rep = denetle.ders_denetle(root, write_baseline_flag=args.baseline_yaz, now=ctx.utcnow())
    ctx._out(args, rep, denetle.render_ders(rep))
    _tazele_dikkat(root)
    return 1 if rep["baseline_asildi"] else 0


def cmd_karar(args) -> int:
    """`bellek karar denetle`: salt okunur karar referans denetimi (her zaman 0)."""
    from .. import denetle
    root = ctx.find_vault(args.vault)
    rep = denetle.karar_denetle(root)
    ctx._out(args, rep, denetle.render_karar(rep))
    _tazele_dikkat(root)
    return 0


def _tazele_dikkat(root: Path) -> None:
    """S-106: elle koşulan denetim kartın dikkat sayılarını da tazeler (gece turunu beklemeden). Fail-open."""
    from .. import night
    night._update_dikkat(root, ctx.utcnow())
