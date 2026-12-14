"""`bellek iste --neden "…" -- <komut>` (S-144): onay gereken komutu kullanıcıya sorar, onaylanırsa bir kez çalıştırır.

Kapı onaysız düzeyin üstündeki komutu RET eder ve ajanı buraya yönlendirir. Motor komutu `duzey` tablosuyla sınıflandırır,
kullanıcıya açık olan HER kanaldan sorar (masaüstü penceresi, kendi terminali, Telegram; ilk gelen kazanır): tek dokunuş
ya da PIN. Onaylanan şey ile çalışan şey aynıdır: gönderimde nesneler sabitlenir, `gh` deposu sabitlenir, argümandaki
dosyaların özeti onaydan sonra yeniden denetlenir (`githubyaz`). Komut kabuksuz çalışır; bileşik komut tek argüman olarak
verilirse `bash -c` ile çalışır ve metni aynen gösterilir.

Root: yalnız TEK komut (`iste -- sudo X …`), PIN'le ve kullanıcı kurulumda izin verdiyse (`pin kur`); PIN yardımcısı
çalıştırır. Hiç onay kanalı yoksa komut çalışmaz; ajan komutu bash bloğuyla kullanıcıya bırakır.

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

from . import duzey, githubyaz
from .githubyaz import GithubYazError as IsteError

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


def hazirla(argv: list[str], cwd: str, vault: Path | None, neden: str | None, kopru) -> dict:
    """Komutu doğrular, düzeyini ve onay metnini kurar. Sormaz, çalıştırmaz."""
    if not argv or not any(a.strip() for a in argv):
        raise IsteError("komut yok: `bellek iste --neden \"…\" -- <komut>`")
    if not neden or not neden.strip():
        raise IsteError("--neden gerekli: kullanıcı onay mesajında neden istendiğini görmeli")
    tek, betik = _coz(argv)
    if tek and os.path.basename(tek[0]) in ("git", "gh") and "/" in tek[0]:
        raise IsteError("`git`/`gh` yolsuz yazılır")
    g = githubyaz.hazirla(tek, cwd, vault) if tek else None
    root = False
    if g is not None:
        d, nedenler, calis = g["duzey"], [g["aciklama"]], g["argv"]
        ek, env, sonra = "\n" + g["metin"], g["env"], g["sonra"]
    else:
        k = duzey.degerlendir(betik, cwd, vault, kopru)
        if k.yasak:
            raise IsteError(k.yasak)
        if any(n.startswith(("git push", "gh ")) for n in k.nedenler):
            raise IsteError("GitHub yazımını ayrı ve tek komut olarak iste (bileşik komutta hedef ve içerik sabitlenemez)")
        d, nedenler, ek, env, sonra = k.duzey, k.nedenler, "", {}, []
        calis = tek or ["/bin/bash", "-c", betik]
        if any(n.startswith("root yetkisiyle") for n in nedenler):
            if not tek or os.path.basename(tek[0]) != "sudo":
                raise IsteError("root komutunu ayrı ve tek komut olarak iste: `bellek iste --neden … -- sudo <komut>`")
            calis = [a for a in tek[1:]]
            while calis[:1] in (["-n"], ["--"]):
                calis = calis[1:]
            if not calis or calis[0].startswith("-") or "=" in calis[0]:
                raise IsteError("sudo seçenekleri kabul edilmez; komutun kendisini yaz")
            root = True
    dosyalar = githubyaz.dosya_ozetleri(calis[1:] if g or tek else shlex_sozcukler(betik), cwd)
    if tek and not root and not g and "/" in calis[0]:
        dosyalar.update(githubyaz.dosya_ozetleri(calis[:1], cwd))
    satir = [f"  {os.path.relpath(y, cwd) if y.startswith(cwd) else y} (sha256 {h[:12]})" for y, h in dosyalar.items()]
    metin = (f"Ajan şu komutu çalıştırmak istiyor:\n\n{betik}\n\nKlasör: {cwd}{ek}\n"
             f"Etkisi: {'; '.join(nedenler) or 'onay gerektirmiyor'}\nDüzey: {duzey.ADLAR[d]}"
             + (" — geri alınamayabilir" if d == duzey.PIN else "")
             + ("\nKullandığı dosyalar:\n" + "\n".join(satir[:20]) + (f"\n  … +{len(satir) - 20}" if len(satir) > 20 else "")
                if satir and d != duzey.ONAYSIZ else "")
             + f"\n\nAjanın gerekçesi (ajanın sözü):\n{neden.strip()[:500]}\n\nOnaylıyor musunuz?")
    return {"duzey": d, "nedenler": nedenler, "betik": betik, "argv": calis, "env": env, "sonra": sonra, "root": root,
            "metin": metin, "dosyalar": dosyalar,
            "baslik": "bellek — " + ("GitHub yazımı" if g else "root komutu" if root else "ajan komutu")
                      + (" (PIN)" if d == duzey.PIN else "")}


def shlex_sozcukler(betik: str) -> list[str]:
    from . import shellgate
    return [x for x in shellgate._tokens(betik.replace("\n", " ; ")) if x]


def calistir(argv: list[str], cwd: str, vault: Path | None, neden: str | None, now: str, kopru, ask=None) -> int:
    """Sorar; onaylanırsa çalıştırır. Dönüş: komutun çıkış kodu, ret 1. Doğrulama/kanal hatası `IsteError`."""
    from . import audit, pin, uzakonay, yetki
    githubyaz.ortami_temizle()
    h = hazirla(argv, cwd, vault, neden, kopru)

    def say(sonuc: str) -> None:
        if vault is not None:
            try:
                audit.count(vault, now, "iste", sonuc=sonuc, duzey=h["duzey"])
            except OSError:
                pass
    dogr = None
    if h["duzey"] != duzey.ONAYSIZ:
        if h["root"] and not pin.durum()["calistir"]:
            raise IsteError("root komutu ajandan çalıştırılamaz: kullanıcı `bellek pin kur` ile PIN'li root iznini açmamış. "
                            "Komutu yanıtın sonunda tek bir ```bash bloğunda kullanıcıya ver")
        dogr = pin.Dogrulayici() if h["duzey"] == duzey.PIN and pin.kurulu() else None
        sor = ask or (lambda: yetki.ask_consent(
            h["baslik"], h["metin"], timeout=max(yetki.ONAY_TIMEOUT, uzakonay.omur()), root=vault, dogrulayici=dogr,
            baglam={"tur": "iste", "duzey": h["duzey"], "komut": h["betik"][:500], "dizin": cwd}))
        try:
            ok = sor()
        except yetki.YetkiError as e:
            raise IsteError(f"onay sorulamadı: {e}. Komutu yanıtın sonunda tek bir ```bash bloğunda kullanıcıya ver, "
                            "kullanıcı kendisi çalıştırsın") from e
        say("onay" if ok else "ret")
        if not ok:
            print("bellek iste: kullanıcı onaylamadı; komut çalıştırılmadı. Başka yoldan deneme.", file=sys.stderr)
            return 1
        # Onay beklenirken (dakikalar) depo, ad, dosya ya da düzey değişmiş olabilir: yeniden hazırla ve karşılaştır.
        s = hazirla(argv, cwd, vault, neden, kopru)
        if any(s[x] != h[x] for x in ("argv", "env", "dosyalar", "duzey", "metin")):
            say("degisti")
            raise IsteError("onaydan sonra komutun kullandığı içerik değişti; çalıştırılmadı. Yeniden iste")
        print(f"bellek iste: onaylandı, çalıştırılıyor: {h['betik'][:300]}", file=sys.stderr)
    if h["root"]:
        if dogr is None:
            raise IsteError("root komutu PIN doğrulanmadan çalıştırılmaz")
        try:
            return dogr.root_calistir(h["argv"], cwd)
        except pin.PinError as e:
            raise IsteError(str(e)) from e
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
