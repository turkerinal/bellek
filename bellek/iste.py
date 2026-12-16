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

import hashlib
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from . import duzey, githubyaz, shellgate
from .githubyaz import GithubYazError as IsteError

_KABUKLAR = shellgate.SHELLS | {"source", "."}
# Çalışma dizinindeki ya da argümandaki dosyayı KOD olarak çalıştıran programlar: kullanıcının (ajanın) yazabildiği
# dosyayla root'ta çalışmaz, çünkü içerik onaydan sonra değişebilir ve onay metninde görünmez.
_KOD_DIZINI = (shellgate.INTERPRETERS - _KABUKLAR) | {
    "make", "gmake", "ninja", "just", "cmake", "meson", "npm", "npx", "pnpm", "yarn", "pip", "pip3", "cargo", "go", "gradle",
    "mvn", "ant", "rake", "git", "gdb", "ansible-playbook", "dkms"}
_KOD_DOSYASI = frozenset({"pacman", "dpkg", "rpm", "apt", "apt-get", "dnf", "zypper", "insmod", "systemctl", "crontab", "at",
                          "chroot", "source", ".", "awk", "gawk", "mawk", "sed"})
# Dosyaya yalnız veri gibi davranan programlar; ötekilere verilen, kullanıcının yazabildiği ÇALIŞTIRILABİLİR dosya koddur
# (`strace ./kur.sh`, `systemd-run …`).
_VERI = frozenset({"cp", "install", "mv", "ln", "rsync", "chmod", "chown", "chgrp", "rm", "rmdir", "mkdir", "ls", "stat", "cat", "tar",
                   "tee", "touch", "file", "du", "df", "echo", "printf", "sha256sum", "md5sum", "cmp", "diff", "readlink",
                   "realpath", "head", "tail", "grep", "chattr", "lsattr", "restorecon", "test", "["})
_PACMAN_YOL = frozenset({"--config", "--hookdir", "--root", "-r", "--dbpath", "-b", "--sysroot", "--gpgdir", "--cachedir"})
_KOPYA = frozenset({"cp", "install", "mv", "rsync", "tar"})
_DIZIN_SINIRI = 5000  # özeti alınacak dizindeki en çok dosya
_ORTAM_KOD = re.compile(r"(?:^|[\s;&|'\"(])(LD_\w+|PATH|PYTHON\w*|PERL5\w*|BASH_ENV|ENV|NODE_\w+|RUBY\w*|GIT_\w+|IFS)=")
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


def _root_denetle(calis: list[str], cwd: str) -> None:
    """Root komutunun çalıştıracağı KOD kullanıcının yazabildiği yerden gelemez. Veri dosyası serbesttir (özeti onaydan
    sonra yeniden denetlenir)."""
    from . import pinkok
    yol = " Komutları tek tek iste ya da yanıtın sonunda bash bloğuyla kullanıcıya ver"
    metin = shlex.join(calis)
    m = _ORTAM_KOD.search(metin)
    if m:
        raise IsteError(f"root komutunda `{m.group(1)}` ayarlanamaz (hangi kodun çalışacağını değiştirir).{yol}")
    komutlar = shellgate.commands(metin, cwd)
    for k, a in enumerate(calis):  # çözümleyici yalnız yazan `-exec`leri izler
        if a in ("-exec", "-execdir", "-ok", "-okdir"):
            komutlar.append((calis[k + 1:], cwd))
    for w, d in komutlar:
        if not w:
            continue
        d, ad = d or cwd, shellgate._cmd(w[0]) or w[0]  # `.` (source) yol adı olarak boştur
        taban = re.sub(r"[-\d.]+$", "", ad)  # `python3.14`, `perl5.40`
        ad = taban if taban in _KOD_DIZINI else ad
        if "$" in w[0] or "`" in w[0]:
            raise IsteError(f"root komutunda çalışacak program belirsiz: {w[0]}.{yol}")
        prog = os.path.join(d, w[0]) if "/" in w[0] else pinkok.program_bul(w[0])
        if prog and not pinkok.kok_denetimli(prog):
            raise IsteError(f"`{w[0]}` kullanıcının yazabildiği bir dosya; root olarak çalıştırılmaz (onaydan sonra "
                            f"değiştirilebilir).{yol}")
        if ad in _KOD_DIZINI and not pinkok.kok_denetimli(d):
            raise IsteError(f"`{ad}` çalışma klasöründeki dosyaları root koduna çevirir ve {d} kullanıcının yazabildiği yer."
                            + yol)
        if ad in _KABUKLAR and not any(re.fullmatch(r"-\w*c\w*", a) for a in w[1:]):
            for a in w[1:2] if ad in ("source", ".") else [x for x in w[1:] if not x.startswith("-")][:1]:
                if not pinkok.kok_denetimli(os.path.join(d, a)):
                    raise IsteError(f"`{ad}` kullanıcının yazabildiği `{a}` dosyasını root olarak çalıştırır.{yol}")
        if ad not in _VERI:
            kesin = ad in _KOD_DIZINI | _KOD_DOSYASI | _KABUKLAR
            for once, a in ((o, y) for o, x in zip(w, w[1:]) for y in dict.fromkeys((x, *_parcala(x)))):
                y = os.path.join(d, a.split("=", 1)[-1])
                if ad in ("systemctl", "pacman") and not a.startswith("-") and once not in _PACMAN_YOL \
                        and "/" not in a and ".pkg.tar" not in a \
                        and not any(re.fullmatch(r"-\w*U\w*|--upgrade", x) for x in w[1:]):
                    continue  # birim ya da paket adı: aynı adlı klasör rastlantıdır
                if a and "\0" not in a and len(a) < 4096 and os.path.lexists(y) and not pinkok.kok_denetimli(y) \
                        and (kesin or os.path.isfile(y) and os.access(y, os.X_OK)):
                    raise IsteError(f"`{ad}` kullanıcının yazabildiği `{a}` dosyasını root olarak çalıştırır.{yol}")


def _parcala(a: str) -> list[str]:
    """Argümanın içindeki komut metni (`script -c './kur.sh a'`)."""
    try:
        return shlex.split(a) if re.search(r"\s", a) else []
    except ValueError:
        return []


def _dizin_ozetleri(calis: list[str], cwd: str) -> dict[str, str]:
    """Root'un kopyaladığı dizinlerin içerik özeti: onaydan sonra eklenen ya da değişen dosya fark edilir."""
    from . import pinkok
    out: dict[str, str] = {}
    if shellgate._cmd(calis[0]) not in _KOPYA:
        return out
    for a in calis[1:]:
        kok = os.path.normpath(os.path.join(cwd, a))
        if a.startswith("-") or not os.path.isdir(kok) or pinkok.kok_denetimli(kok):
            continue
        h, n = hashlib.sha256(), 0
        for d, alt, dosyalar in os.walk(kok):
            alt.sort()
            for ad in sorted([*dosyalar, *(x for x in alt if os.path.islink(os.path.join(d, x)))]):
                y, n = os.path.join(d, ad), n + 1
                if n > _DIZIN_SINIRI:
                    raise IsteError(f"`{a}` klasörü root'un kopyalaması için çok büyük ({_DIZIN_SINIRI} dosyadan fazla): içeriği "
                                    "sabitlenemez; komutu yanıtın sonunda bash bloğuyla kullanıcıya ver")
                h.update(os.fsencode(os.path.relpath(y, kok)) + b"\0")
                if os.path.islink(y):
                    h.update(os.fsencode(os.readlink(y)))
                elif os.path.isfile(y):
                    h.update(githubyaz.dosya_ozetleri([y], cwd).get(y, "okunamadı").encode())
        out[kok] = h.hexdigest()
    return out


def _gorunen(betik: str) -> str:
    """Çok satırlı betiğin her satırı işaretlenir: betik metni onay penceresinin kendi satırlarını taklit edemesin."""
    return betik if "\n" not in betik else "\n".join("│ " + x for x in betik.split("\n"))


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
            if not tek or os.path.basename(tek[0]) != "sudo":
                raise IsteError("root komutunu ayrı ve tek komut olarak iste: `bellek iste --neden … -- sudo <komut>`")
            calis = [a for a in tek[1:]]
            while calis[:1] in (["-n"], ["--"]):
                calis = calis[1:]
            if not calis or calis[0].startswith("-") or "=" in calis[0]:
                raise IsteError("sudo seçenekleri kabul edilmez; root komutunun kendisini yaz")
            _root_denetle(calis, cwd)
            root = True
    dosyalar = githubyaz.dosya_ozetleri(calis[1:] if g or tek else shlex_sozcukler(betik), cwd)
    if tek and not root and not g and "/" in calis[0]:
        dosyalar.update(githubyaz.dosya_ozetleri(calis[:1], cwd))
    if root:
        dosyalar.update(_dizin_ozetleri(calis, cwd))
    satir = [f"  {os.path.relpath(y, cwd) if y.startswith(cwd) else y} (sha256 {h[:12]})" for y, h in dosyalar.items()]
    metin = (f"Ajan şu komutu çalıştırmak istiyor:\n\n{_gorunen(betik)}\n\nKlasör: {cwd}{ek}\n"
             f"Etkisi: {'; '.join(nedenler) or 'onay gerektirmiyor'}\nDüzey: {duzey.ADLAR[d]}"
             + (" — geri alınamayabilir" if d == duzey.PIN else "")
             + ("\nKullandığı dosyalar:\n" + "\n".join(satir[:20]) + (f"\n  … +{len(satir) - 20}" if len(satir) > 20 else "")
                if satir and d != duzey.ONAYSIZ else "")
             + f"\n\nAjanın gerekçesi (ajanın sözü):\n{' '.join(neden.split())[:500]}\n\nOnaylıyor musunuz?")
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
            baglam={"tur": "iste", "duzey": h["duzey"], "komut": h["betik"][:500], "dizin": cwd,
                    "root_pin": bool(h["root"])}))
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
