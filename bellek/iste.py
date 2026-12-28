"""`bellek iste --neden "…" -- <komut>` (S-144): onay gereken komutu kullanıcıya sorar, onaylanırsa bir kez çalıştırır.

Kapı onaysız düzeyin üstündeki komutu RET eder ve ajanı buraya yönlendirir. Motor komutu `duzey` tablosuyla sınıflandırır.
S-167 onay yolları: (1) Claude Code oturumunda kapı kullanıcıya ekranda 4 haneli kod gösterir (`ekrankod`); kullanıcı
kodu sohbete yazar, ajan `bellek iste --kod <kod> -- <komut>` çalıştırır. (2) Telegram kuruluysa aynı istek oradan da
onaylanabilir (ayrık bekleyici); onaylanınca ajan aynı komutu kodsuz yeniden çalıştırır. (3) Kullanıcının kendi
terminalinde soru ve kod basılır. Hangisi önce gelirse o geçerlidir. Onaylanan şey ile çalışan şey aynıdır: gönderimde nesneler sabitlenir, `gh` deposu sabitlenir, argümandaki
dosyaların özeti onaydan sonra yeniden denetlenir (`githubyaz`). Komut kabuksuz çalışır; bileşik komut tek argüman olarak
verilirse `bash -c` ile çalışır ve metni aynen gösterilir.

Root komutu bu yoldan çalışmaz (S-161: sabit PIN yardımcısı kaldırıldı): sudoers kataloğundaki bakım işleri `bellek yetki`
ile, ötekiler kullanıcının kendi terminalinde. Hiç onay kanalı yoksa komut çalışmaz; ajan komutu bash bloğuyla kullanıcıya
bırakır.

Kalan risk (RESIDUAL-RISK): çalıştırılan betik dosyasının içeriği onay metninde görünmez, yalnız özeti sabitlenir.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from . import duzey, githubyaz, shellgate
from .githubyaz import GithubYazError as IsteError


class IsteBekliyor(Exception):
    """`--onay-bekle` turu onaysız bitti (çıkış 3): ajan aynı komutu yeniden çalıştırır."""

_KABUK = re.compile(r"[;|&<>$`(){}*?\[\]~\n#!]")


def _coz(argv: list[str]) -> tuple[list[str] | None, str]:
    """(tek komutun sözcükleri | None (bileşik betik), kabuk metni)."""
    if len(argv) == 1:
        s = argv[0].strip()
        if _KABUK.search(re.sub(r"'[^']*'", "", s)):
            return None, s
        try:
            w = shlex.split(s)
        except ValueError:
            return None, s
        return w, shlex.join(w)
    return list(argv), shlex.join(argv)


def _gorunen(betik: str) -> str:
    """Çok satırlı betiğin her satırı işaretlenir: betik metni onay sorusunun kendi satırlarını taklit edemesin."""
    return betik if "\n" not in betik else "\n".join("│ " + x for x in betik.split("\n"))


def hazirla(argv: list[str], cwd: str, vault: Path | None, neden: str | None) -> dict:
    """Komutu doğrular, düzeyini ve onay metnini kurar. Sormaz, çalıştırmaz."""
    if not argv or not any(a.strip() for a in argv):
        raise IsteError("komut yok: `bellek iste --neden \"…\" -- <komut>`")
    if not neden or not neden.strip():
        raise IsteError("--neden gerekli: kullanıcı onay mesajında neden istendiğini görmeli")
    tek, betik = _coz(argv)
    if tek and os.path.basename(tek[0]) in ("git", "gh") and "/" in tek[0]:
        raise IsteError("`git`/`gh` yolsuz yazılır")
    g = githubyaz.hazirla(tek, cwd, vault) if tek else None
    if g is not None:
        d, nedenler, calis = g["duzey"], [g["aciklama"]], g["argv"]
        ek, env, sonra = "\n" + g["metin"], g["env"], g["sonra"]
    else:
        k = duzey.degerlendir(betik, cwd, vault)
        if k.yasak:
            raise IsteError(k.yasak)
        # Kapı `iste` çağrısının içine bakmaz: oradaki insan kapıları ve gönderim taraması burada uygulanır.
        from . import pushgate
        if shellgate.proposal_decision(betik) or shellgate.user_shell_api(betik):
            raise IsteError("bu komut kullanıcının kendi onay kanalını taklit ediyor; çalıştırılmaz")
        red = pushgate.check(betik, cwd, vault)
        if red:
            raise IsteError(red)
        if any(n.startswith(("git push", "gh ")) for n in k.nedenler):
            raise IsteError("GitHub yazımını ayrı ve tek komut olarak iste (bileşik komutta hedef ve içerik sabitlenemez)")
        d, nedenler, ek, env, sonra = k.duzey, k.nedenler, "", {}, []
        calis = tek or ["/bin/bash", "-c", betik]
        if any(n.startswith("root yetkisiyle") for n in nedenler):
            raise IsteError("root komutu ajandan çalıştırılamaz: sudoers kataloğundaki bakım işleri `bellek yetki` ile; "
                            "ötekini yanıtın sonunda tek bir ```bash bloğunda kullanıcıya ver")
    dosyalar = githubyaz.dosya_ozetleri(calis[1:] if g or tek else shlex_sozcukler(betik), cwd)
    if tek and not g and "/" in calis[0]:
        dosyalar.update(githubyaz.dosya_ozetleri(calis[:1], cwd))
    satir = [f"  {os.path.relpath(y, cwd) if y.startswith(cwd) else y} (sha256 {h[:12]})" for y, h in dosyalar.items()]
    metin = (f"Ajan şu komutu çalıştırmak istiyor:\n\n{_gorunen(betik)}\n\nKlasör: {cwd}{ek}\n"
             f"Etkisi: {'; '.join(nedenler) or 'onay gerektirmiyor'}\nDüzey: {duzey.ADLAR[d]}"
             + (" — geri alınamayabilir" if d == duzey.PIN else "")
             + ("\nKullandığı dosyalar:\n" + "\n".join(satir[:20]) + (f"\n  … +{len(satir) - 20}" if len(satir) > 20 else "")
                if satir and d != duzey.ONAYSIZ else "")
             + f"\n\nAjanın gerekçesi (ajanın sözü):\n{' '.join(neden.split())[:500]}\n\nOnaylıyor musunuz?")
    return {"duzey": d, "nedenler": nedenler, "betik": betik, "argv": calis, "env": env, "sonra": sonra,
            "metin": metin, "dosyalar": dosyalar,
            "baslik": "bellek — " + ("GitHub yazımı" if g else "ajan komutu")
                      + (" (PIN)" if d == duzey.PIN else "")}


def shlex_sozcukler(betik: str) -> list[str]:
    from . import shellgate
    return [x for x in shellgate._tokens(betik.replace("\n", " ; ")) if x]


def calistir(argv: list[str], cwd: str, vault: Path | None, neden: str | None, now: str, ask=None,
             kod: str | None = None, bekle: bool = False, bekle_sn: float | None = None) -> int:
    """Sorar; onaylanırsa çalıştırır. Dönüş: komutun çıkış kodu, ret 1. Doğrulama/kanal hatası `IsteError`.
    `kod`: kapının ekranda gösterdiği 4 haneli onay kodu (S-167)."""
    from . import audit, ekrankod, otonom, uzakonay, yetki
    githubyaz.ortami_temizle()
    h = hazirla(argv, cwd, vault, neden)

    def say(sonuc: str) -> None:
        if vault is not None:
            try:
                audit.count(vault, now, "iste", sonuc=sonuc, duzey=h["duzey"])
            except OSError:
                pass
    ekran = None
    if h["duzey"] != duzey.ONAYSIZ and vault is not None and not (otonom.kapsar(h["duzey"], vault) and kod is None):
        ekran = ekrankod.dogrula(vault, cwd, h["betik"], kod)
        if ekran == "yok" and (kod is not None or bekle) and ekrankod.tamamlandi(vault, ekrankod.anahtar(cwd, h["betik"])):
            print("bellek iste: bu istek zaten onaylandı ve komut çalıştırıldı (bekleme turu ya da önceki çağrı); "
                  "bir şey yapma, komutu yeniden çalıştırma", file=sys.stderr)
            return 0
        if bekle and kod is None and ekran in ("bekliyor", "yok"):
            # S-167 ek 6, bütün CLI'larda aynı: ajan bunu ÖN PLANDA çalıştırır; tek tur en çok `BEKLE_TUR` sn (her
            # CLI'ın komut süre sınırının altında). Telegram onayı ya da kullanıcının sohbete yazdığı kod gelirse komut
            # çalışır (çıkış 0); gelmezse çıkış 3, ajan aynı komutu yeniden çalıştırır; istek kapandıysa çıkış 2.
            durum = "kapali" if ekran == "yok" else ekrankod.bekle_tur(
                vault, ekrankod.anahtar(cwd, h["betik"]), ekrankod.BEKLE_TUR if bekle_sn is None else bekle_sn)
            if durum == "bekliyor":
                raise IsteBekliyor("onay henüz gelmedi: aynı komutu (`iste --onay-bekle ...`) hemen yeniden çalıştır; "
                                   "istek 10 dakika geçerli. Kullanıcı turu durdurup kodu yazarsa `iste --kod <kod>` kullan")
            ekran = ekrankod.dogrula(vault, cwd, h["betik"], None) if durum == "onayli" else "yok"
            if ekran != "tamam":
                raise IsteError("istek kapandı (kodla tamamlandı, iptal edildi ya da süresi doldu): bu bekleyişi bırak, "
                                "komutu bir daha çalıştırma; gerekirse kullanıcıya sor")
        if ekran == "yazilmadi":
            say("kod_yazilmadi")
            raise IsteError("kod doğru, ama kullanıcı onu kendi mesajında yazmadı: onay kullanıcının yazmasına bağlıdır. "
                            "Kullanıcıya kodu ve komutu göster, kodu KENDİSİNİN yazmasını iste, turu bitir")
        if ekran in ("yanlis", "iptal"):
            say("kod_" + ekran)
            raise IsteError("onay kodu yanlış; " + ("3 yanlış deneme: istek iptal edildi. Komutu yeniden çalıştır, kapı yeni "
                                                    "kod gösterir" if ekran == "iptal" else "kullanıcıdan kodu yeniden iste")
                            + ". Kodu tahmin etme, başka yoldan deneme")
        if kod is not None and ekran == "yok":
            raise IsteError("bu komut için bekleyen onay kodu yok ya da süresi doldu: komutu doğrudan çalıştır, kapı "
                            "kullanıcıya yeni kod gösterir")
        if ekran == "bekliyor":
            raise IsteError("onay henüz gelmedi: kullanıcıdan ekrandaki 4 haneli kodu iste, sonra `bellek iste --kod <kod> "
                            "...` ile çalıştır" + (" (kullanıcı Telegram'dan onayladığını söylerse aynı komutu kodsuz "
                                                   "yeniden çalıştır)" if uzakonay.etkin() else "") + ". Turu bitir ve bekle")
    if ekran == "tamam":
        say("kod")
        print(f"bellek iste: onaylandı (kod ya da Telegram), çalıştırılıyor: {h['betik'][:300]}", file=sys.stderr)
    elif h["duzey"] != duzey.ONAYSIZ:
        sor = ask or (lambda: yetki.ask_consent(
            h["baslik"], h["metin"], timeout=max(yetki.ONAY_TIMEOUT, uzakonay.omur()), root=vault,
            baglam={"tur": "iste", "duzey": h["duzey"], "komut": h["betik"][:500], "dizin": cwd}))
        try:
            ok = sor()
        except yetki.YetkiError as e:
            if os.environ.get("CLAUDECODE"):  # S-167: kod ekranda; mesaj ne yapılacağını söyler
                raise IsteError(str(e)) from e
            raise IsteError(f"onay sorulamadı: {e}. Komutu yanıtın sonunda tek bir ```bash bloğunda kullanıcıya ver, "
                            "kullanıcı kendisi çalıştırsın") from e
        say("onay" if ok else "ret")
        if not ok:
            print("bellek iste: kullanıcı onaylamadı; komut çalıştırılmadı. Başka yoldan deneme.", file=sys.stderr)
            return 1
        # Onay beklenirken (dakikalar) depo, ad, dosya ya da düzey değişmiş olabilir: yeniden hazırla ve karşılaştır.
        s = hazirla(argv, cwd, vault, neden)
        if any(s[x] != h[x] for x in ("argv", "env", "dosyalar", "duzey", "metin")):
            say("degisti")
            raise IsteError("onaydan sonra komutun kullandığı içerik değişti; çalıştırılmadı. Yeniden iste")
        print(f"bellek iste: onaylandı, çalıştırılıyor: {h['betik'][:300]}", file=sys.stderr)
    prog = shutil.which(h["argv"][0], path=None) if "/" not in h["argv"][0] else os.path.join(cwd, h["argv"][0])
    if not prog or not os.access(prog, os.X_OK):
        raise IsteError(f"bu sistemde `{h['argv'][0]}` yok")
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", **h["env"]}
    try:
        rc = subprocess.run([prog, *h["argv"][1:]], cwd=cwd, stdin=subprocess.DEVNULL, env=env).returncode
        for k in h["sonra"] if rc == 0 else []:
            subprocess.run(k, cwd=cwd, stdin=subprocess.DEVNULL, env=env, stdout=subprocess.DEVNULL)
    except OSError as e:
        raise IsteError(f"çalıştırılamadı: {e}") from e
    return rc


def telegram_bekle(vault: Path, a: str) -> int:
    """Ayrık süreç (S-167): bekleyen ekran-kodu isteğini Telegram'a da sorar. Onay gelirse istek onaylı işaretlenir;
    istek kodla tüketilir ya da süresi dolarsa Telegram isteği kapanır. Komutu ÇALIŞTIRMAZ."""
    import time
    from . import ekrankod, uzakonay
    d = ekrankod.oku(vault, a)
    if d is None or not uzakonay.etkin():
        return 1
    try:
        istek = uzakonay.istek_ac(d["baslik"], d["metin"], {"tur": "iste", "duzey": d["duzey"], "komut": d["betik"][:500]},
                                  root=vault, komut=d.get("komut") or d["betik"], dizin=d.get("cwd") or None)
    except (uzakonay.UzakOnayError, OSError) as e:
        print(f"bellek: Telegram'dan sorulamadı: {e}", file=sys.stderr)
        return 1
    try:
        while ekrankod.bekliyor(vault, a) and not istek.kapali and not istek.suresi_doldu():
            k = istek.isle(1.0)
            if k is True:
                ekrankod.telegram_onayla(vault, a)
                return 0
            if k is False:
                ekrankod.iptal(vault, a)
                return 1
        return 1
    finally:
        if not istek.kapali:
            istek.kapat("ekrandan_yanitlandi" if istek.karar is None else None)
