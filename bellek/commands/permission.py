"""Yetki, otonom mod, uzak onay ve kapı komutları."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from . import context as ctx
from .. import gate


def _uzak_onay_sohbet_sec(adaylar: list[tuple[int, str]]) -> list[int] | None:
    """`kur`da izinli sohbetleri sorar. Bilinen sohbetler (yönlendiricinin eşleştiği, mevcut/eski ayar) numaralı
    listelenir; numara, virgülle birden çok numara ya da elle sohbet kimliği yazılabilir. Liste yalnız öneridir."""
    if adaylar:
        print("Bu hesapta bilinen Telegram sohbetleri:")
        for i, (sid, ad) in enumerate(adaylar, 1):
            print(f"  {i}) {sid}  · {ad}")
        ham = input("Seç (numara; virgülle birden çok; Enter = 1; ya da sohbet kimliğini yaz): ").strip()
    else:
        print("Bilinen Telegram sohbeti bulunamadı (yönlendirici henüz eşleşmemiş olabilir: python3 -m yonlendirici "
              "eslestir).")
        ham = input("İzin verilecek Telegram sohbet kimliği (sayısal; virgülle birden çok): ").strip()
    parcalar = [x.strip() for x in ham.split(",") if x.strip()]
    if not parcalar:
        if adaylar:
            return [adaylar[0][0]]
        print("bellek uzak-onay: en az bir sohbet kimliği gerekir", file=sys.stderr)
        return None
    secim: list[int] = []
    for x in parcalar:
        try:
            n = int(x)
        except ValueError:
            print(f"bellek uzak-onay: '{x}' numara ya da sayısal sohbet kimliği değil", file=sys.stderr)
            return None
        sid = adaylar[n - 1][0] if adaylar and 1 <= n <= len(adaylar) and x.isdigit() and len(x) <= 3 else n
        if sid not in secim:
            secim.append(sid)
    return secim


def cmd_iste(args) -> int:
    """S-144: onay gereken komut (`bellek iste --neden "…" -- <komut>`). Düzeyi `duzey` belirler,
    onayı kullanıcı verir (sohbete yazılan onay kodu, kendi terminali, Telegram; S-167), motor komutu bir kez çalıştırır."""
    from .. import iste
    komut = list(args.komut or [])
    if komut[:1] == ["--"]:
        komut = komut[1:]
    try:
        root = ctx._iste_kasasi(args.vault)
    except (SystemExit, ValueError) as e:
        print(f"bellek iste: {e}", file=sys.stderr)
        return 2
    if args.telegram_bekle:  # kapının başlattığı ayrık Telegram bekleyicisi (S-167)
        return iste.telegram_bekle(root, args.telegram_bekle)
    try:
        return iste.calistir(komut, os.getcwd(), root, args.neden, ctx.utcnow(), kod=args.kod, bekle=args.onay_bekle)
    except iste.IsteBekliyor as e:  # S-167 ek 6: bekleme turu onaysız bitti; ajan yeniden çalıştırır
        print(f"bellek iste: {e}", file=sys.stderr)
        return 3
    except iste.IsteError as e:
        print(f"bellek iste: {e}", file=sys.stderr)
        return 2


def cmd_otonom(args) -> int:
    """S-150 otonom mod: onay soran işleri sormadan yapmak (uzak sunucu, SSH, Telegram, kendi ajanın). `ac` varsayılanı
    tek dokunuşluk işler; PIN düzeyi her zaman sorulur (S-166). Kullanıcının kendi terminalinden (SSH dahil) hemen
    açılır; ajan oturumundan açmak bir kez sorulur (onay sistemini gevşetir). Kapatmak onaysızdır."""
    from .. import otonom
    root = ctx.find_vault(args.vault)
    now = ctx.utcnow()
    simdiki = otonom.ayar(root)
    if args.op == "durum":
        son = otonom.son_onaylar(root)
        d = {"otonom": simdiki, "son": son}
        satir = [f"otonom mod: {'AÇIK (' + otonom.ADLAR[simdiki] + ' sormadan yapılır)' if simdiki else 'kapalı'}"]
        satir += [f"  {x.get('ts')} · {x.get('duzey')} · {x.get('komut')}" for x in son]
        ctx._out(args, d, "\n".join(satir))
        return 0
    if args.op == "kapat":
        if simdiki is None:
            print("bellek otonom: zaten kapalı")
            return 0
        try:
            res = otonom.kaydet(root, now, None, "kullanıcı kapattı")
        except otonom.OtonomError as e:
            print(f"bellek otonom: {e}", file=sys.stderr)
            return 1
        ctx._out(args, res, "otonom mod KAPATILDI: onay gereken işler yine sorulur")
        return 0
    hedef = otonom.DUGME
    if simdiki == hedef:
        print(f"bellek otonom: zaten açık ({otonom.ADLAR[hedef]})")
        return 0
    if not ctx._interactive_human():
        metin = (f"Ajan otonom modu açmak istiyor: {otonom.ADLAR[hedef]} bundan sonra SORULMADAN yapılacak "
                 f"(policy.json, kasayla birlikte gider). Kapatmak: ./bellek otonom kapat\n\nOnaylıyor musunuz?")
        if not ctx._insan_onayi(root, now, "bellek — otonom mod", metin, {"tur": "otonom", "duzey": "pin"},
                            "otonom modu kendi terminalinde aç: ./bellek otonom ac",
                            "otonom"):
            return 1
    try:
        res = otonom.kaydet(root, now, hedef, "kullanıcı açtı")
    except otonom.OtonomError as e:
        print(f"bellek otonom: {e}", file=sys.stderr)
        return 1
    ctx._out(args, res, f"otonom mod AÇIK: {otonom.ADLAR[hedef]} artık sorulmadan yapılır (pencere, terminal ve Telegram "
                    "beklenmez). PIN düzeyindeki işler yine sorulur, yasak işler yapılmaz. İz: ./bellek otonom durum · Kapatmak: "
                    "./bellek otonom kapat")
    return 0


def cmd_uzak_onay(args) -> int:
    """S-139/S-146 uzak onay: ekrandaki onayları Telegram'dan vermek (tek dokunuş; PIN düzeyinde rastgele 4 haneli kod).
    Açmak/kapatmak YALNIZ kullanıcının kendi etkileşimli terminalinden (ajan kendine onay kanalı kuramaz, kanalı da susturamaz)."""
    import getpass
    from .. import uzakonay
    if args.op in ("durum", "bekleyenler"):
        if args.op == "durum":
            d = uzakonay.durum()
            ctx._out(args, d, f"uzak onay: {'AÇIK' if d['etkin'] else 'kapalı'}"
                 + (f" · sohbetler: {', '.join(map(str, d['sohbetler']))} · istek ömrü {d['omur_sn']} sn"
                    if d["etkin"] else "")
                 + (f" · UYDU: {d['uydu']['ad']} ({d['uydu']['cihaz']}); soruyu ana cihaz Telegram'a iletir" if d.get("uydu") else "")
                 + f" · bekleyen: {d['bekleyen']}" + (" · KİLİTLİ (çok yanlış deneme)" if d["kilitli"] else "")
                 + ("" if d["destek"] else " · bu sistem desteklemiyor (Unix soketi yok)")
                 + (f"\nUYARI: {d['ayar']} var ama güvenilir/geçerli değil (root'a ait, başkasının yazamadığı dosya "
                    "olmalı): kapalı sayılıyor" if d["guvenilmez"] else "")
                 + ("\nUYARI: kurulu ayar eski (PIN'li) sürümden; artık okunmaz (S-142). Kendi terminalinde yeniden "
                    "kur: ./bellek uzak-onay kur" if d.get("eski_surum") else "")
                 + ("\nUYARI: kullanıcı dizinindeki eski ayar artık okunmaz (S-141); kendi terminalinde yeniden kur: "
                    "./bellek uzak-onay kur" if d["eski_ayar"] else ""))
        else:
            b = uzakonay.bekleyenler()
            ctx._out(args, b, "\n".join(f"{x['id'][:12]} {x['baslik']} (bitiş {x['bitis']})" for x in b) or "bekleyen yok")
        return 0
    if args.op.startswith("uydu-") and args.op != "uydu-kur":
        return _uydu(args)
    if not ctx._interactive_human():
        print(f"bellek uzak-onay {args.op}: yalnız kullanıcının kendi terminalinden çalışır; ajan oturumundan "
              "reddedildi. Kendi terminalinde: ./bellek uzak-onay " + args.op, file=sys.stderr)
        return 1
    if args.op == "kapat":
        try:
            print("uzak onay kapatıldı" if uzakonay.kapat() else "uzak onay zaten kapalı")
        except uzakonay.UzakOnayError as e:
            print(f"bellek uzak-onay: {e}", file=sys.stderr)
            return 1
        return 0
    # kur
    if not uzakonay.destekleniyor():
        print("bellek uzak-onay: bu sistem desteklemiyor (Unix soketi gerekir)", file=sys.stderr)
        return 1
    if args.op == "uydu-kur":
        return _uydu_kur(args)
    soh = args.sohbet or []
    if soh:
        try:
            sohbetler = [int(x) for x in soh]
        except ValueError:
            print("bellek uzak-onay: sohbet kimliği sayısal olmalı", file=sys.stderr)
            return 2
    else:
        sohbetler = _uzak_onay_sohbet_sec(uzakonay.bilinen_sohbetler())
        if sohbetler is None:
            return 2
        print(f"İzin verilecek sohbetler: {', '.join(map(str, sohbetler))}")
    token = uzakonay.yonlendirici_token()
    if token:
        print("Telegram bot token'ı yönlendiricinin token dosyasından alındı.")
    else:
        token = getpass.getpass("Telegram bot token'ı (yönlendiricinin token dosyası bulunamadı; 123456789:AA…): ").strip()
    print(f"Ayar root'a ait {uzakonay.AYAR_YOLU} dosyasına yazılır: sudo kendi şifreni sorar.")
    try:
        omur = uzakonay.OMUR_VARSAYILAN if args.omur is None else args.omur
        res = uzakonay.kur(sohbetler, token, omur_sn=omur)
    except uzakonay.UzakOnayError as e:
        print(f"bellek uzak-onay: {e}", file=sys.stderr)
        return 1
    ctx._out(args, res, f"uzak onay AÇIK · sohbetler: {', '.join(map(str, res['sohbetler']))} · istek ömrü "
         f"{res['omur_sn']} sn\nOnay mesajını bellek kendisi gönderir. Geri alınabilir işler tek düğme; PIN düzeyindeki "
         "işler Onayla'dan sonra Telegram'a gelen rastgele 4 haneli kodu ister (yönlendirici 0.10.0+ gerekir; PIN "
         "kurmanız gerekmez). Kapatmak: ./bellek uzak-onay kapat")
    return 0


def _uydu_kur(args) -> int:
    """Uyduda, bir kez, insan eliyle (S-197): ana cihazın açık anahtarına güvenmek. Sır istemez, sır yazmaz."""
    from .. import cihaz, uyduonay, uzakonay
    k = cihaz.kimlik()
    acik = " ".join(str(args.onaylayan or "").split()[:2])
    if not uyduonay.ACIK_RE.fullmatch(acik):
        print("bellek uzak-onay uydu-kur: --onaylayan 'ssh-ed25519 AAAA…' gerekli (ana cihazda: ./bellek uzak-onay "
              "uydu-anahtar)", file=sys.stderr)
        return 2
    print(f"Bu cihaz: {k.get('ad') or k['id']} ({k['id']})\nOnayları imzalayacak ana cihaz anahtarı: "
          f"{uyduonay.parmak_izi(acik)}\nAyar root'a ait {uzakonay.AYAR_YOLU} dosyasına yazılır: sudo kendi şifreni sorar.")
    if os.path.lexists(uzakonay.AYAR_YOLU):
        print("UYARI: var olan uzak onay ayarının yerine geçer.")
    try:
        omur = uzakonay.OMUR_VARSAYILAN if args.omur is None else args.omur
        res = uyduonay.kur(acik, k["id"], k.get("ad") or k["id"], omur_sn=omur)
    except uzakonay.UzakOnayError as e:
        print(f"bellek uzak-onay: {e}", file=sys.stderr)
        return 1
    ctx._out(args, res, "uydu onayı AÇIK: bu cihazın onayları terminalden ya da ana cihazın Telegram sohbetinden verilir; "
                        "ilk gelen geçer. Kapatmak: ./bellek uzak-onay kapat")
    return 0


def _uydu(args) -> int:
    from .. import cihaz, uyduonay, uzakonay
    if args.op == "uydu-dinle":
        def yaz(m: dict) -> None:
            sys.stdout.write(json.dumps(m, ensure_ascii=True) + "\n")
            sys.stdout.flush()
        return uyduonay.dinle(sys.stdin.fileno(), yaz)
    if args.op == "uydu-role":
        return uyduonay.role_calistir()
    if args.op == "uydu-anahtar":
        a = uyduonay.acik_anahtar()
        if a is None:
            print("bellek uzak-onay: imza anahtarı yok; önce bir uydu ekle: ./bellek uzak-onay uydu-ekle", file=sys.stderr)
            return 1
        ctx._out(args, {"anahtar": a, "parmak_izi": uyduonay.parmak_izi(a), "uydular": uyduonay.uydular()},
             f"{a}\n{uyduonay.parmak_izi(a)}\nUyduda, kullanıcının terminalinde bir kez: ./bellek uzak-onay uydu-kur "
             f"--onaylayan '{a}'")
        return 0
    # uydu-ekle / uydu-cikar: onay kanalını değiştirir; ajan da isteyebilir ama kararı kullanıcı verir (PIN düzeyi).
    root, now = ctx.find_vault(args.vault), ctx.utcnow()
    try:
        if not args.cihaz:
            raise uzakonay.UzakOnayError("--cihaz gerekli (uydunun adı ya da kimliği)")
        kay = cihaz.bul(root, args.cihaz)
        if args.op == "uydu-ekle":
            if kay is None:
                raise uzakonay.UzakOnayError(f"kasada böyle bir cihaz yok: {args.cihaz}")
            kimlik_ham = (args.kimlik or "").strip()
            kimlik_yol = os.path.abspath(os.path.expanduser(kimlik_ham)) if kimlik_ham else ""
            u = uyduonay.uydu_dogrula({"cihaz": kay["id"], "ad": kay.get("ad") or kay["id"], "ssh": args.ssh,
                                       "kimlik": kimlik_yol,
                                       "bellek": args.bellek_yolu or (
                                           str(root / "bellek") if args.ssh == uyduonay.KASA else None)})
            yol = ("Bağlantı: kasa kutusu (kasanın özel uzak deposu)" if u["ssh"] == uyduonay.KASA else
                   f"Bağlantı: {u['ssh']} · SSH anahtarı: {u['kimlik']} · uydudaki komut: {u['bellek']}")
            metin = (f"{u['ad']} ({u['cihaz']}) cihazının onay istekleri bu cihazdan Telegram'a iletilsin; verdiğin karar imzalanıp "
                     f"oraya gönderilsin.\n{yol}"
                     "\nUydu bunu ancak sen orada `uydu-kur` ile bu anahtara güvenince kabul eder.\n\nOnaylıyor musunuz?")
        else:
            u = None
            metin = f"{args.cihaz} cihazının onayları artık Telegram'a iletilmesin.\n\nOnaylıyor musunuz?"
        if not ctx._insan_onayi(root, now, "bellek — uydu onayı", metin, {
                "tur": "uzak_onay", "duzey": "pin", "komut": f"uzak-onay {args.op}"},
                f"kendi terminalinde çalıştır: ./bellek uzak-onay {args.op} …", "uydu_onay"):
            return 1
        if u is None:
            print("uydu çıkarıldı" if uyduonay.uydu_sil(kay["id"] if kay else args.cihaz) else "böyle bir uydu kaydı yok")
            return 0
        a = uyduonay.anahtar_olustur()
        uyduonay.uydu_yaz(u)
    except uzakonay.UzakOnayError as e:
        print(f"bellek uzak-onay {args.op}: {e}", file=sys.stderr)
        return 2
    ctx._out(args, {"uydu": u, "anahtar": a, "parmak_izi": uyduonay.parmak_izi(a)},
         f"uydu eklendi: {u['ad']} · imza anahtarı {uyduonay.parmak_izi(a)}\nUyduda bir kez, kullanıcının terminalinde: "
         f"./bellek uzak-onay uydu-kur --onaylayan '{a}'\nAracı: ./bellek uzak-onay uydu-role (servis örneği: docs/uzak-onay.tr.md)")
    return 0


def cmd_yetki(args) -> int:
    """Dar sudo yetkisi (S-48). Bu cihazın şifresi saklanmaz; sınır sudoers'tır, kurulumu kullanıcı yapar."""
    import getpass
    from .. import yetki
    try:
        if args.op == "durum":
            rows = yetki.status()
            lines = [f"{'●' if r['etkin'] else '○'} {r['eylem']:<28} sudoers:{'izinli' if r['sudoers'] else '-':<7} "
                     f"{'' if r['sistemde'] else '(bu sistemde yok) '}{r['aciklama']}" for r in rows]
            if not any(r["etkin"] for r in rows):
                lines.append("Etkin eylem yok. Kullanıcı: `bellek yetki kur [eylem …]`, sonra üretilen betiği `sudo sh` ile çalıştırır.")
            lines.append(f"onay: {'her seferinde (terminal ya da Telegram)' if yetki.onay_required() else 'YOK'}")
            d = yetki.denetim_kurulu()
            lines.append(f"bağımlılık denetimi: betik {d['betik']} · pacman kancası {d['kanca']}"
                         + ("" if d == {"betik": "güncel", "kanca": "güncel"} else
                            " → `bellek yetki kur` ve üretilen betiği `sudo sh` ile çalıştırın"))
            ctx._out(args, rows, "\n".join(lines))
            return 0
        if args.op == "kur":
            from .. import uyduonay
            uydu = ("\nBu cihazın onayları şu an eşleştirmeyle ana cihazın Telegram'ına gidiyor; root yetkisi kurulunca o yol KAPANIR. "
                    "Açık kalması için ana cihazda `./bellek uzak-onay uydu-anahtar` çalıştırın, yazdığı `uydu-kur` komutunu burada "
                    "bir kez verin" if uyduonay.eslesmeye_bagli() else "")
            out = Path(args.cikti) if args.cikti else yetki.config_file().with_name("yetki-kur.sh")
            r = yetki.plan_install(args.eylem, getpass.getuser(), out, ctx.utcnow(), onay=not args.onaysiz)
            ctx._out(args, r, f"etkin: {', '.join(r['eylemler'])} · onay: {'her seferinde' if r['onay'] else 'YOK'}\nkurulum betiği: {r['betik']}\nsha256: {r['sha256']}\n"
                          f"Önce okuyun, sonra KENDİNİZ çalıştırın: sudo sh {r['betik']}\n"
                          f"sudo yetkiniz yoksa: su - -c 'sh {r['betik']}'\n"
                          f"Doğrulama: bellek yetki durum{uydu}")
            return 0
        if args.op == "kaldir":
            out = Path(args.cikti) if args.cikti else yetki.config_file().with_name("yetki-kaldir.sh")
            r = yetki.plan_uninstall(out)
            ctx._out(args, r, f"yapılandırmadan çıkarıldı.\nkaldırma betiği: {r['betik']}\nÇalıştırın: sudo sh {r['betik']}")
            return 0
        if args.op == "denetle":
            if not args.eylem:
                print("kullanım: bellek yetki denetle <paket …>", file=sys.stderr)
                return 2
            ok, cikti = yetki.bagimlilik_denetimi(args.eylem)
            print(cikti)
            return 0 if ok else 3
        if args.op == "calistir":
            if not args.eylem:
                print("kullanım: bellek yetki calistir <eylem> [paket …] --neden \"…\"", file=sys.stderr)
                return 2
            try:
                root = ctx.find_vault(args.vault)
            except SystemExit:
                root = None
            if args.cihaz:
                from .device_password import calistir
                return calistir(args, root)
            return yetki.run(args.eylem[0], root, ctx.utcnow(), neden=args.neden, extra=args.eylem[1:])
    except yetki.YetkiError as e:
        print(f"bellek yetki: {e}", file=sys.stderr)
        return 2
    return 2


def cmd_gate(args) -> int:
    root = ctx.find_vault(args.vault)
    if not args.target:
        print("bellek gate: hedef yol gerekli", file=sys.stderr)
        return 2
    dec = gate.decide(root, args.axis, {"target": args.target})
    ctx._out(args, dec.__dict__, f"{'İZİN' if dec.permit else 'RET'} · {dec.reason} · policy {dec.policy_sha256[:12]}")
    return 0 if dec.permit else 1
