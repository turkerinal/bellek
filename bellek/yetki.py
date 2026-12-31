"""Dar sudo yetkisi (S-48): ajan, kullanıcının onayladığı SABİT bakım komutlarını şifresiz çalıştırır.

BU cihazın şifresi hiçbir yerde saklanmaz: ne vault'ta, ne yapılandırmada, ne modelin bağlamında. (Öteki cihazların parolası
isteğe bağlı saklanır; yalnız buradan kurulan root aracısı açabilir: S-210, `cihazparola`.) Asıl sınır işletim
sistemidir: `/etc/sudoers.d/bellek-yetki` yalnız katalogdaki eylemlerin TAM argüman listesini NOPASSWD
yapar (joker yok; argümansız betik `""` ile argüman almaz). Bu dosyayı kullanıcı kendi şifresiyle bir kez
kurar (`sudo sh <betik>`); ajan sudoers'ı genişletemez, çünkü genişletmek yine şifre ister.

bellek bunun önüne iki katman koyar (sınır değil, erken ve açıklamalı RET + iz):
- Kabuk kapısı (`check`): sudo'ya şifre besleme (`-S/--stdin`, `-A/--askpass`, `SUDO_ASKPASS`) HER ZAMAN
  RET. Yetki etkinse izinli bir eylemle birebir eşleşmeyen her sudo çağrısı RET (ör. `bash -c "sudo …"`).
- Onay (S-49): `calistir` somut bir `--neden` ister ve çalıştırmadan önce kullanıcıya modelin
  yanıtlayamayacağı kanaldan sorar (S-167: kendi terminali ya da Telegram); onay ayarı root'a ait `/etc/bellek-yetki.json`'dadır, ajan kapatamaz. Onay
  açıkken kabuktan doğrudan sudo (katalog komutu bile) RET: her root işlemi onaydan geçer.
- Denetim: `bellek yetki calistir` (onay/ret + gerekçe) ve kapıdan geçen her sudo çağrısı `log/` satırı bırakır.

Bu modül YAPMAZ: şifre okumaz/saklamaz, sudoers'ı kendisi yazmaz (root gerekir), joker üretmez.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path
from . import _io

SUDOERS_PATH = "/etc/sudoers.d/bellek-yetki"
WRAP_DIR = "/usr/local/libexec/bellek-yetki"
POLICY_PATH = "/etc/bellek-yetki.json"
ONAY_TIMEOUT = 120

# 2026-11-14 dersi: `pacman -Rns` yetim listesinin BAĞIMLILIKLARINI da (-s) kaldırır; squashfuse yetimdi, onunla
# fuse2 gitti ve AppImage'lar (OpenChamber) açılmaz oldu. Bir paketin "yetim" olması onu kimsenin kullanmadığını
# değil, onu İSTEYEN paketin kalmadığını gösterir: paket dışı kullanıcılar (AppImage, elle kurulan ikili) görünmez.
# KORU: kaldırılırsa paket yöneticisinin göremeyeceği şeyleri kıran paketler. Sarmalayıcı bunları kaldırmaz,
# kalıcı korumak için "elle kuruldu" (asexplicit) işaretler; böylece bir daha yetim sayılmazlar.
YETIM_KORU = ("fuse2", "fuse3", "fuse-common", "squashfuse", "libappimage", "appimagetool",
              "flatpak", "xdg-desktop-portal", "pinentry", "gnupg", "sudo", "linux-firmware")

# Bağımlılık denetimi (2026-11-15): pacman yalnız paketler arası bağı bilir; `-Rs` isteğe bağlı bağımlılığı da
# yok sayar (fuse2, shelly'nin isteğe bağlı bağımlılığıydı ve yine de gitti). Bu betik root sahipli kurulur;
# hem yetim sarmalayıcısı hem pacman kancası (HER `pacman -R`, el ile ya da paru/yay ile) onu çağırır.
DENETIM_PATH = f"{WRAP_DIR}/bagimlilik-denetim"
HOOK_PATH = "/etc/pacman.d/hooks/bellek-bagimlilik.hook"
_DENETIM = r"""#!/bin/sh
# bellek: paket KALDIRMADAN ÖNCE bağımlılık denetimi (2026-11-15).
# pacman yalnız PAKETLER arası bağımlılığı bilir; paket dışı kullanıcıları (AppImage, ~/.local/bin ikilileri,
# /opt ve /usr/local programları, .desktop/autostart/systemd/cron girdileri, kullanıcı betikleri) göremez.
# 2026-11-14'te fuse2 böyle gitti. Bu betik o boşluğu kapatır:
#   1. pacman -Dk (veritabanı tutarlılığı)
#   2. isteğe bağlı bağımlılık: kaldırılacak paket kurulu bir paketin "Optional For" listesindeyse
#   3. paket dışı ELF ikililer kaldırılacak paketin kütüphanesine bağlıysa (readelf NEEDED)
#   4. AppImage varsa libfuse.so.2 / libfuse3.so.3 gerekli sayılır (AppImage runtime'ı dlopen eder)
#   5. kaldırılacak paketin komutu bir .desktop/autostart/systemd/cron girdisinde ya da kullanıcı betiğinde geçiyorsa
# Kullanım: bagimlilik-denetim <paket>...   ya da pacman kancası: bagimlilik-denetim --hook (hedefler stdin'den)
# Çıkış: 0 temiz, 3 ENGEL, 2 hata. Kanca kipinde yalnız -R/--remove işleminde engeller; güncelleme sırasındaki
# değiştirme (replaces) kaldırmalarında uyarır. Bir kerelik atlama yalnız root ile: touch /run/bellek-bagimlilik-atla
set -u
export LC_ALL=C PATH=/usr/bin:/bin
ATLA=/run/bellek-bagimlilik-atla
kip=dogrudan
if [ "${1:-}" = "--hook" ]; then
    kip=kanca; shift
    set -- $(cat)
fi
[ "$#" -ge 1 ] || { echo "bağımlılık denetimi: paket yok"; exit 0; }

engelle=1
if [ "$kip" = kanca ]; then
    engelle=0
    if [ -r "/proc/$PPID/cmdline" ]; then
        for a in $(tr '\0' '\n' < "/proc/$PPID/cmdline"); do
            case "$a" in --remove|-R*) engelle=1 ;; --*) ;; -[A-Za-z]*R*) case "$a" in -S*|-U*|-Q*|-D*|-F*|-T*) ;; *) engelle=1 ;; esac ;; esac
        done
    fi
    if [ -e "$ATLA" ] && [ "$(id -u)" = 0 ] && [ "$(stat -c %u "$ATLA")" = 0 ]; then
        rm -f "$ATLA"
        echo "bellek bağımlılık denetimi: bir kerelik ATLANDI ($ATLA)"
        exit 0
    fi
fi

t=$(mktemp -d) || exit 2
trap 'rm -rf "$t"' EXIT
printf '%s\n' "$@" | sort -u > "$t/plan"
: > "$t/engel"
engel() { echo "$*" >> "$t/engel"; }

# 1. veritabanı
pacman -Dk >/dev/null 2>"$t/dk" || engel "pacman -Dk veritabanı tutarsız: $(head -c 300 "$t/dk" | tr '\n' ' ')"

# 2. isteğe bağlı bağımlılık
while read -r p; do
    pacman -Qq -- "$p" >/dev/null 2>&1 || continue
    of=$(pacman -Qi -- "$p" | sed -n 's/^Optional For *: //p')
    [ -n "$of" ] && [ "$of" != None ] || continue
    kalan=""
    for o in $of; do grep -qx -- "$o" "$t/plan" || kalan="$kalan $o"; done
    [ -n "$kalan" ] && engel "$p: kurulu paketlerin isteğe bağlı bağımlılığı:$kalan"
done < "$t/plan"

# kaldırılacak dosyalar, kütüphaneler, komutlar
pacman -Qlq $(cat "$t/plan") 2>/dev/null | sort -u > "$t/dosya"
grep -E '/lib[^/]*/[^/]+\.so(\.[0-9.]+)?$' "$t/dosya" | sed 's|.*/||' | sort -u > "$t/lib.ham"
grep -E '^/usr/bin/[^/]+$' "$t/dosya" | sed 's|.*/||' | sort -u > "$t/bin"
# aynı adlı kütüphaneyi kaldırılmayan başka bir paket de sağlıyorsa sorun yok
: > "$t/lib"
while read -r l; do
    sahip=$(pacman -Qoq "/usr/lib/$l" 2>/dev/null | head -1)
    if [ -n "$sahip" ] && ! grep -qx -- "$sahip" "$t/plan"; then continue; fi
    echo "$l" >> "$t/lib"
done < "$t/lib.ham"

evler=""
for h in /home/* /root; do [ -d "$h" ] && [ -r "$h" ] && evler="$evler $h"; done

# 3. paket dışı ELF ikililer
if [ -s "$t/lib" ]; then
    dizinler="/opt /usr/local"
    for h in $evler; do dizinler="$dizinler $h/.local/bin $h/.local/lib $h/.local/opt $h/bin $h/opt $h/Applications"; done
    for d in $dizinler; do [ -d "$d" ] && find "$d" -maxdepth 6 -type f \( -perm -u+x -o -name '*.so*' \) -size -600M 2>/dev/null; done \
        | grep -vxF -f "$t/dosya" > "$t/elf" || true
    while IFS= read -r f; do
        readelf -d "$f" 2>/dev/null | sed -n 's/.*Shared library: \[\(.*\)\]/\1/p' | while read -r n; do
            grep -qx -- "$n" "$t/lib" && echo "$f kütüphaneye bağlı: $n (paket dışı program)"
        done
    done < "$t/elf" >> "$t/engel"
fi

# 4. AppImage
if grep -qxE 'libfuse\.so\.2|libfuse3\.so\.3' "$t/lib"; then
    for h in $evler; do
        find "$h" -maxdepth 4 \( -path "$h/.*" ! -path "$h/.local" ! -path "$h/.local/*" \) -prune -o \
            -type f -iname '*.appimage' -print 2>/dev/null
    done > "$t/appimage"
    find /opt /usr/local -maxdepth 4 -type f -iname '*.appimage' 2>/dev/null >> "$t/appimage"
    if [ -s "$t/appimage" ]; then
        for l in $(grep -xE 'libfuse\.so\.2|libfuse3\.so\.3' "$t/lib"); do
            engel "$l: AppImage'lar bu kütüphaneyle açılır: $(head -3 "$t/appimage" | tr '\n' ' ')"
        done
    fi
fi

# 5. komut başvuruları
if [ -s "$t/bin" ]; then
    : > "$t/kaynak"
    for h in $evler; do
        for d in "$h/.local/share/applications" "$h/.config/autostart" "$h/.config/systemd/user"; do
            [ -d "$d" ] && grep -rhE '^(Exec|TryExec|ExecStart[A-Za-z]*|ExecStop[A-Za-z]*)=' "$d" 2>/dev/null | sed "s|^|$d: |"
        done >> "$t/kaynak"
        for d in "$h/.local/bin" "$h/bin"; do
            [ -d "$d" ] || continue
            for f in "$d"/*; do
                [ -f "$f" ] && head -c 2 "$f" 2>/dev/null | grep -q '#!' && sed "s|^|$f: |" "$f"
            done
        done >> "$t/kaynak"
    done
    for d in /etc/systemd/system /var/spool/cron; do
        [ -d "$d" ] && grep -rhE '' "$d" 2>/dev/null | grep -vE '^\s*#' | sed "s|^|$d: |"
    done >> "$t/kaynak"
    while read -r b; do
        hit=$(grep -E "(^|[^A-Za-z0-9._+-])(/usr/bin/)?$(printf '%s' "$b" | sed 's/[.+]/\\&/g')([^A-Za-z0-9._+-]|$)" "$t/kaynak" | head -1)
        [ -n "$hit" ] && engel "$b komutu kullanılıyor: $(printf '%s' "$hit" | cut -c1-200)"
    done < "$t/bin"
fi

if [ -s "$t/engel" ]; then
    if [ "$engelle" = 1 ]; then
        echo "bellek bağımlılık denetimi: ENGEL — kaldırma durduruldu:" >&2
        sed 's/^/  - /' "$t/engel" >&2
        [ "$kip" = kanca ] && echo "  (bilerek kaldırmak için bir kerelik: sudo touch $ATLA)" >&2
        exit 3
    fi
    echo "bellek bağımlılık denetimi: UYARI (güncelleme sırasında kaldırma; engellenmedi):"
    sed 's/^/  - /' "$t/engel"
    exit 0
fi
echo "bellek bağımlılık denetimi: temiz ($(wc -l < "$t/plan") paket)"
exit 0
"""

_HOOK = f"""[Trigger]
Operation = Remove
Type = Package
Target = *

[Action]
Description = bellek: kaldırılacak paketlerin bağımlılık denetimi (AppImage, paket dışı programlar, isteğe bağlı)
When = PreTransaction
Exec = {DENETIM_PATH} --hook
AbortOnFail
NeedsTargets
"""

_YETIM = """#!/bin/sh
# bellek yetki: yetim paketleri kaldırır (bağımlılık olarak kurulmuş, artık hiçbir paketin istemediği).
# KORU listesindekiler (ve -s ile sürüklenecek olanlar) kaldırılmaz, elle kuruldu işaretlenir.
set -eu
export LC_ALL=C PATH=/usr/bin:/bin
KORU="__KORU__"
for k in $KORU; do
    if pacman -Qq -- "$k" >/dev/null 2>&1 && [ -n "$(pacman -Qdq -- "$k" 2>/dev/null)" ]; then
        pacman -D --asexplicit -- "$k" >/dev/null && echo "korundu (elle kuruldu işaretlendi): $k"
    fi
done
yetim=$(pacman -Qdtq || true)
if [ -z "$yetim" ]; then
    echo "yetim paket yok"
    exit 0
fi
# shellcheck disable=SC2086
plan=$(pacman -Rnsp --print-format '%n' $yetim) || { echo "RET: kaldırma planı çıkarılamadı" >&2; exit 2; }
for k in $KORU; do
    if printf '%s\\n' "$plan" | grep -qx -- "$k"; then
        echo "RET: korunan paket kaldırılacaktı: $k" >&2; exit 2
    fi
done
# Bağımlılık denetimi ZORUNLU: betik yoksa ya da engel bulursa temizlik yapılmaz.
[ -x __DENETIM__ ] || { echo "RET: bağımlılık denetimi kurulu değil (__DENETIM__); bellek yetki kur" >&2; exit 2; }
# shellcheck disable=SC2086
__DENETIM__ $plan || { echo "RET: bağımlılık denetimi geçmedi, hiçbir paket kaldırılmadı" >&2; exit 2; }
echo "kaldırılacak: $(echo $plan | tr '\\n' ' ')"
# shellcheck disable=SC2086
exec pacman -Rns --noconfirm $yetim
"""

# S-50: resmi depolar. Yalnız dağıtımın imzalı depoları; *-testing, AUR, chaotic-aur ve kullanıcı depoları YOK.
RESMI_DEPOLAR = ("core", "extra", "multilib",
                 "cachyos", "cachyos-v3", "cachyos-core-v3", "cachyos-extra-v3",
                 "cachyos-v4", "cachyos-core-v4", "cachyos-extra-v4",
                 "cachyos-znver4", "cachyos-core-znver4", "cachyos-extra-znver4")
EN_COK_PAKET = 10          # tek çağrıda adıyla istenebilecek paket
EN_COK_ISLEM = 150         # bağımlılıklarla birlikte toplam kurulacak paket
_PAKET = re.compile(r"[a-z0-9@_+][a-z0-9@._+-]{0,99}")

# Root sahipli sarmalayıcı: SINIR BUDUR (Python tarafındaki ön denetim yalnız erken açıklama + pencere bilgisi).
_RESMI_KUR = """#!/bin/sh
# bellek yetki (S-50): YALNIZ resmi depolardan, imzası zorunlu paket KURAR.
# Yok: AUR, yerel dosya (-U), URL, grup, sanal paket, depo/ön ek, kaldırma, -Sy/-Syu, pacman seçeneği.
set -eu
export LC_ALL=C PATH=/usr/bin:/bin
RESMI="__RESMI__"
EN_COK_PAKET=__EN_COK_PAKET__
EN_COK_ISLEM=__EN_COK_ISLEM__
ret() { echo "RET: $*" >&2; exit 2; }
[ "$#" -ge 1 ] || ret "en az bir paket adı gerekir"
[ "$#" -le "$EN_COK_PAKET" ] || ret "tek seferde en çok $EN_COK_PAKET paket"
for p in "$@"; do
    printf '%s\\n' "$p" | grep -Eqx '[a-z0-9@_+][a-z0-9@._+-]{0,99}' || ret "geçersiz paket adı: $p"
    pacman -Si -- "$p" >/dev/null 2>&1 || ret "depolarda tam adıyla paket değil (grup/sanal/yok): $p"
done
imza_zorunlu() {
    printf '%s\\n' "$1" | grep -Eqx '(Package)?Required' || return 1
    if printf '%s\\n' "$1" | grep -Eqx '(Package)?(Optional|Never|TrustAll)'; then return 1; fi
    return 0
}
genel=$(pacman-conf SigLevel)
plan=$(pacman -Sp --needed --print-format '%r %n' -- "$@") || ret "işlem planı çıkarılamadı"
if [ -z "$plan" ]; then echo "hepsi zaten kurulu: $*"; exit 0; fi
adet=$(printf '%s\\n' "$plan" | grep -c .)
[ "$adet" -le "$EN_COK_ISLEM" ] || ret "işlem çok büyük: $adet paket (sınır $EN_COK_ISLEM)"
for depo in $(printf '%s\\n' "$plan" | cut -d' ' -f1 | sort -u); do
    case " $RESMI " in *" $depo "*) ;; *) ret "resmi olmayan depo: $depo ($(printf '%s\\n' "$plan" | grep "^$depo " | cut -d' ' -f2 | tr '\\n' ' '))" ;; esac
    sl=$(pacman-conf --repo="$depo" SigLevel)
    [ -n "$sl" ] || sl=$genel
    imza_zorunlu "$sl" || ret "imza zorunlu değil: $depo ($sl)"
done
echo "kurulacak ($adet):"
printf '%s\\n' "$plan" | sed 's/^/  /'
exec pacman -S --needed --noconfirm -- "$@"
"""

# Katalog kodda durur ve gözden geçirilmiştir: her eylem root'a keyfi kod çalıştırma yolu açmayan, sabit
# argümanlı bir bakım komutudur. `systemctl`, kabuk ve editör bilinçli olarak YOK (birim dosyasıyla, doğrudan
# root kodu çalıştırır). Doğrudan `pacman -S/-U` YOK; tek istisna `resmi-paket-kur` (S-50): argüman alan tek eylem,
# sınırı root sahipli sarmalayıcıdır (yalnız resmi + imzalı depo, tam paket adı, kaldırma/güncelleme yok).
CATALOG: dict[str, dict] = {
    "paket-onbellek": {
        "argv": ["/usr/bin/paccache", "-rk1"],
        "aciklama": "pacman önbelleğinde her paketin yalnız son sürümünü bırakır",
        "geri": "kısmen: silinen eski sürümler gerekirse yeniden indirilir",
    },
    "kaldirilmis-paket-onbellek": {
        "argv": ["/usr/bin/paccache", "-ruk0"],
        "aciklama": "kaldırılmış paketlerin önbellekteki dosyalarını siler",
        "geri": "kısmen: dosyalar gerekirse yeniden indirilir",
    },
    "yetim-paketler": {
        "argv": [f"{WRAP_DIR}/yetim-paketler"],
        "script": _YETIM.replace("__KORU__", " ".join(YETIM_KORU)).replace("__DENETIM__", DENETIM_PATH),
        "onizle": "yetim_plani",
        "needs": "/usr/bin/pacman",
        "aciklama": "artık hiçbir paketin gerektirmediği bağımlılıkları (ve onların bağımlılıklarını) kaldırır; "
                    "korunan paketler (fuse2 vb.) kaldırılmaz",
        "geri": "evet: paketler yeniden kurulabilir (snap-pac varsa işlem öncesi anlık görüntü alınır)",
    },
    "flatpak-kullanilmayan": {
        "argv": ["/usr/bin/flatpak", "uninstall", "--unused", "-y", "--noninteractive"],
        "aciklama": "hiçbir uygulamanın kullanmadığı Flatpak runtime'larını kaldırır",
        "geri": "evet: bir uygulama isterse Flatpak runtime'ı yeniden indirir",
    },
    "resmi-paket-kur": {
        "argv": [f"{WRAP_DIR}/resmi-paket-kur"],
        "script": _RESMI_KUR.replace("__RESMI__", " ".join(RESMI_DEPOLAR))
                            .replace("__EN_COK_PAKET__", str(EN_COK_PAKET))
                            .replace("__EN_COK_ISLEM__", str(EN_COK_ISLEM)),
        "args": "paket",
        "needs": "/usr/bin/pacman",
        "aciklama": "YALNIZ resmi, imzalı depolardan adı verilen paketleri kurar (AUR/yerel dosya/kaldırma yok)",
        "geri": "evet: pacman -Rns ile kaldırılır (snap-pac varsa işlem öncesi anlık görüntü alınır)",
    },
    "clamav-imza": {
        "argv": ["/usr/bin/freshclam"],
        "paket": "clamav",
        "aciklama": "ClamAV virüs imza veritabanını günceller (freshclam; indirme clamav kullanıcısıyla)",
        "geri": "gerekmez: yalnız /var/lib/clamav imza dosyaları yenilenir",
    },
    "rkhunter-referans": {
        "argv": ["/usr/bin/rkhunter", "--propupd", "--nocolors"],
        "paket": "rkhunter",
        "aciklama": "rkhunter'ın sistem dosyası referansını şimdiki hâle göre kaydeder (paket güncellemesinden sonra)",
        "geri": "evet: yeniden çalıştırılır; DİKKAT: sistem temiz değilse kirli hâli referans alır",
    },
    "rkhunter-tara": {
        "argv": ["/usr/bin/rkhunter", "--check", "--sk", "--rwo", "--nocolors"],
        "paket": "rkhunter",
        "aciklama": "rkhunter rootkit taraması (yalnız uyarıları gösterir; sistemi değiştirmez)",
        "geri": "gerekmez: salt okuma taraması (günlüğü /var/log/rkhunter.log'a yazar)",
    },
    # S-210: tek başına bir bakım işi değil, öteki cihazlara giden parola aracısıdır. `istege_bagli`: yalnız adı yazılırsa
    # kurulur. `ic`: `calistir <ad>` ve kabuktan doğrudan sudo ile çağrılmaz; yolu `calistir <işlem> --cihaz <ad>`dır.
    "cihaz-araci": {
        "argv": [f"{WRAP_DIR}/cihaz-araci"],
        "script": lambda: _cihazaraci().metin(),
        "kur_ek": ['[ -x /usr/bin/python3 ] || { echo "/usr/bin/python3 gerekir (Debian: apt install python3)" >&2; exit 1; }',
                   f"{WRAP_DIR}/cihaz-araci --kur"],
        "needs": "/usr/bin/ssh",
        "needs_ipucu": "OpenSSH istemcisi gerekir. Debian/Ubuntu: `apt install openssh-client`, Arch: openssh, Fedora: openssh-clients",
        "istege_bagli": True,
        "ic": True,
        "aciklama": "öteki cihazlarda sabit yönetim işlerini saklı parolayla yapar; parolayı yalnız root'a ait bu aracı açar",
        "geri": "işleme göre değişir: `bellek cihaz parola-durum`",
    },
}


def _cihazaraci():
    from . import cihazaraci  # tembel: kanca her kabuk komutunda bu modülü yükler
    return cihazaraci


def _betik(ad: str) -> str:
    s = CATALOG[ad]["script"]
    return s() if callable(s) else s

_USER = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
# sudoers Cmnd argümanında `,` `:` `=` `\` özeldir; boşluk ve joker anlamı değiştirir. Hiçbiri kabul edilmez.
_ARG = re.compile(r"[A-Za-z0-9_./+@%-]+")
_SUDO = re.compile(r"(?<![\w./-])sudo(?![\w.-])")
# sudo seçenekleri komuttan önce gelir: `sudo [seçenekler] -S …`, `sudo -nS …`, `sudo --askpass …`.
_FEED = re.compile(r"(?<![\w./-])sudo(?:\s+(?:-[ugCDhprtU]\s+\S+|--?[\w-]+(?:=\S+)?))*?\s+"
                   r"(?:-[A-Za-z]*[SA][A-Za-z]*|--stdin|--askpass)(?=[\s'\";|&)]|$)")
_ASKPASS_ENV = re.compile(r"\bSUDO_ASKPASS\s*=|\bexport\s+SUDO_ASKPASS\b")
_QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"")
_EXEC_BEFORE = re.compile(r"(?:(?<![\w-])-[A-Za-z]*c|(?<![\w-])eval)\s+$")
_COMMENT = re.compile(r"(?m)(^|[\s;&|])#.*$")
_LIST_ONLY = frozenset({"-l", "-ll", "-nl", "-ln", "--list"})
_HARMLESS = frozenset({"-l", "-ll", "-nl", "-ln", "-k", "-K", "-V", "--list", "--reset-timestamp",
                       "--remove-timestamp", "--version"})


class YetkiError(Exception):
    pass


# --- yapılandırma -------------------------------------------------------------------------------------------

def config_file() -> Path:
    # Boş `XDG_CONFIG_HOME` "ayarlanmamış" sayılır (spec); yoksa yapılandırma CWD'ye göreli olurdu.
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "bellek" / "config.json"


def _read_config() -> dict:
    try:
        return json.loads(config_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


# E-8 (S-74) tasarım: "yetki kurulu mu, hangi eylemler" sorusunun KAYNAĞI root'a ait durumdur (kurulum betiğinin
# yazdığı /etc/bellek-yetki.json: ajan değiştiremez). Kullanıcı yapılandırması (~/.config/bellek/config.json,
# vault dışı: ajan Edit/Write ile silebilirdi → kapı "yetki yok" sanıp onay katmanını atlardı) YALNIZ root durumu
# hiç yokken yedektir (kurulum betiği henüz çalışmadı / yetki hiç kurulmadı). `plan_uninstall` yapılandırmayı hemen
# silmez: root betiği çalışana dek root durumu hâlâ geçerlidir; betik çalışıp dosya kalkınca `kaldirilacak` işareti
# yapılandırmayı sıfırlar.
ROOT_STATE_PATH = POLICY_PATH  # testlerde geçici yola yönlendirilir


def _root_state(path: str | None = None) -> dict | None:
    """Root'a ait, başkasının yazamadığı durum dosyası (geçerliyse sözlük); yoksa/güvenilmezse None."""
    try:
        p = path or ROOT_STATE_PATH
        st = os.stat(p)
        if st.st_uid != 0 or st.st_mode & 0o022:
            return None
        with open(p, encoding="utf-8") as f:
            v = json.load(f)
        return v if isinstance(v, dict) else None
    except (OSError, ValueError):
        return None


def enabled() -> list[str]:
    """Bu makinede etkin eylemler: root durumu varsa ondan, yoksa yapılandırmadan (katalogda olmayan ad yok sayılır)."""
    root = _root_state()
    if root is not None and isinstance(root.get("eylemler"), list):
        # Alanı olmayan (eski biçim) root durumu kaynak sayılmaz: boş liste kapıyı kapatırdı, yapılandırmaya düşülür.
        names = root.get("eylemler")
        return [n for n in (names if isinstance(names, list) else []) if isinstance(n, str) and n in CATALOG]
    cfg = _read_config()
    if cfg.get("yetki_kaldirilacak"):  # kaldırma betiği çalıştı (root durumu yok): yapılandırma bayat
        try:
            _save_enabled([])
        except OSError:
            pass
        return []
    y = cfg.get("yetki") or {}
    names = y.get("eylemler") if isinstance(y, dict) else None
    return [n for n in (names or []) if n in CATALOG]


def _save_enabled(names: list[str]) -> None:
    p = config_file()
    cfg = _read_config()
    cfg.pop("yetki_kaldirilacak", None)
    if names:
        cfg["yetki"] = {"eylemler": names}
    else:
        cfg.pop("yetki", None)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="")
    tmp.replace(p)


def available(name: str) -> bool:
    e = CATALOG[name]
    return Path(e.get("needs") or e["argv"][0]).exists()


# --- sudoers ve kurulum betiği -------------------------------------------------------------------------------

def _validate(names: list[str], user: str) -> None:
    if user == "root":
        raise YetkiError("bellek root olarak çalışıyor: root'a karşı bu sınır işlemez. Normal bir hesap açın (`adduser <ad>`) ve "
                         "bellek'i onunla çalıştırın")
    if not _USER.fullmatch(user or ""):
        raise YetkiError(f"geçersiz kullanıcı adı: {user!r}")
    if not names:
        raise YetkiError("en az bir eylem gerekir")
    for n in names:
        if n not in CATALOG:
            raise YetkiError(f"katalogda yok: {n} (bilinenler: {', '.join(CATALOG)})")
        argv = CATALOG[n]["argv"]
        if not argv[0].startswith("/") or not all(_ARG.fullmatch(a) for a in argv):
            raise YetkiError(f"güvensiz argüman: {n}")


def sudoers_text(names: list[str], user: str, stamp: str = "") -> str:
    _validate(names, user)
    cmds = []
    for n in names:
        argv = CATALOG[n]["argv"]
        if CATALOG[n].get("args"):
            # Argüman alan TEK tür (S-50): sudoers'ta argümansız yol = her argüman. Sınır root sahipli
            # sarmalayıcıdır; yalnız WRAP_DIR'deki, bu modülün yazdığı betiğe izin verilir.
            if not argv[0].startswith(WRAP_DIR + "/") or len(argv) != 1 or "script" not in CATALOG[n]:
                raise YetkiError(f"argüman alan eylem yalnız root sahipli sarmalayıcı olabilir: {n}")
            cmds.append(argv[0])
        else:
            cmds.append(" ".join(argv) if len(argv) > 1 else f'{argv[0]} ""')
    head = ("# bellek yetki — `bellek yetki kur` üretti" + (f" ({stamp})" if stamp else "") + ". Elle düzenlemeyin.\n"
            "# Yalnız aşağıdaki TAM komutlar şifresiz; joker yok, başka argüman kabul edilmez.\n")
    return head + "Cmnd_Alias BELLEK_YETKI = " + ", \\\n    ".join(cmds) + f"\n{user} ALL=(root) NOPASSWD: BELLEK_YETKI\n"


def policy_text(names: list[str], onay: bool) -> str:
    return json.dumps({"onay": "her-seferinde" if onay else "yok", "eylemler": names}, ensure_ascii=False) + "\n"


def install_script(names: list[str], user: str, stamp: str = "", onay: bool = True) -> str:
    sudoers = sudoers_text(names, user, stamp)
    parts = ["#!/bin/sh",
             "# bellek yetki kurulumu. ÖNCE OKUYUN, sonra: sudo sh <bu dosya>",
             "# Yaptığı: aşağıdaki betikleri root sahipliğinde kurar, sudoers parçasını visudo ile denetleyip",
             f"# {SUDOERS_PATH} olarak (0440) yerleştirir. Denetim geçmezse hiçbir şey değişmez.",
             "set -eu",
             '[ "$(id -u)" = 0 ] || { echo "root olarak çalıştırın: sudo sh $0" >&2; exit 1; }',
             "PATH=$PATH:/usr/local/sbin:/usr/sbin:/sbin; export PATH  # `su` ile açılan root kabuğunda sbin olmayabilir",
             'command -v visudo >/dev/null || { echo "sudo paketi gerekir (Debian: apt install sudo)" >&2; exit 1; }',
             'tmp=$(mktemp)', "trap 'rm -f \"$tmp\"' EXIT",
             "cat > \"$tmp\" <<'BELLEK_YETKI_EOF'", sudoers.rstrip("\n"), "BELLEK_YETKI_EOF",
             'visudo -cf "$tmp"']
    scripts = [(CATALOG[n]["argv"][0], _betik(n)) for n in names if "script" in CATALOG[n]]
    if scripts:
        parts.append(f"install -d -o root -g root -m 0755 {WRAP_DIR}")
        for path, body in scripts:
            parts += [f"cat > {path}.tmp <<'BELLEK_YETKI_EOF'", body.rstrip("\n"), "BELLEK_YETKI_EOF",
                      f"chown root:root {path}.tmp", f"chmod 0755 {path}.tmp", f"mv -f {path}.tmp {path}"]
    parts += [k for n in names for k in CATALOG[n].get("kur_ek", ())]
    parts += [f"install -d -o root -g root -m 0755 {WRAP_DIR}",
              f"cat > {DENETIM_PATH}.tmp <<'BELLEK_YETKI_EOF'", _DENETIM.rstrip("\n"), "BELLEK_YETKI_EOF",
              f"chown root:root {DENETIM_PATH}.tmp", f"chmod 0755 {DENETIM_PATH}.tmp", f"mv -f {DENETIM_PATH}.tmp {DENETIM_PATH}",
              f"install -d -o root -g root -m 0755 {Path(HOOK_PATH).parent}",
              f"cat > {HOOK_PATH}.tmp <<'BELLEK_YETKI_EOF'", _HOOK.rstrip("\n"), "BELLEK_YETKI_EOF",
              f"chown root:root {HOOK_PATH}.tmp", f"chmod 0644 {HOOK_PATH}.tmp", f"mv -f {HOOK_PATH}.tmp {HOOK_PATH}"]
    parts += [f"cat > {POLICY_PATH}.tmp <<'BELLEK_YETKI_EOF'", policy_text(names, onay).rstrip("\n"), "BELLEK_YETKI_EOF",
              f"chown root:root {POLICY_PATH}.tmp", f"chmod 0644 {POLICY_PATH}.tmp", f"mv -f {POLICY_PATH}.tmp {POLICY_PATH}",
              f'install -o root -g root -m 0440 "$tmp" {SUDOERS_PATH}',
              f'echo "bellek yetki kuruldu: {", ".join(names)} (onay: {"her seferinde" if onay else "YOK"})"']
    return "\n".join(parts) + "\n"


def uninstall_script() -> str:
    return "\n".join([
        "#!/bin/sh", "# bellek yetki kaldırma. ÖNCE OKUYUN, sonra: sudo sh <bu dosya>", "set -eu",
        '[ "$(id -u)" = 0 ] || { echo "root olarak çalıştırın: sudo sh $0" >&2; exit 1; }',
        f"rm -f {SUDOERS_PATH} {POLICY_PATH} {HOOK_PATH}", f"rm -rf {WRAP_DIR}",
        "# Cihaz parola aracısının anahtarları: silinince anahtar kasasındaki mühürlü parolalar bir daha AÇILMAZ (S-210).",
        f"rm -rf {_cihazaraci().DIZIN}", 'echo "bellek yetki kaldırıldı"']) + "\n"


def write_script(text: str, out: Path) -> tuple[Path, str]:
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _io.O_BINARY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.chmod(out, 0o600)
    return out, hashlib.sha256(text.encode("utf-8")).hexdigest()


def plan_install(names: list[str] | None, user: str, out: Path, stamp: str = "", onay: bool = True) -> dict:
    """Etkin eylemleri yapılandırmaya yazar ve kurulum betiğini üretir. Root gerektiren adımı ÇALIŞTIRMAZ."""
    if sys.platform != "linux":
        raise YetkiError("bellek yetki yalnız Linux'ta (sudoers) çalışır")
    if names:
        chosen = list(dict.fromkeys(names))
        _validate(chosen, user)
        # Paketi henüz kurulmamış eylem (ör. clamav-imza) açıkça istenirse kabul: sudoers olmayan komutu çalıştıramaz,
        # paket resmi depodan kurulunca eylem kullanılabilir olur.
        missing = [n for n in chosen if not available(n) and not CATALOG[n].get("paket")]
        if missing:
            raise YetkiError(". ".join([f"bu sistemde çalıştırılamaz (komut yok): {', '.join(missing)}",
                                        *(CATALOG[n]["needs_ipucu"] for n in missing if "needs_ipucu" in CATALOG[n])]))
    else:
        chosen = [n for n in CATALOG if available(n) and not CATALOG[n].get("istege_bagli")]
    path, digest = write_script(install_script(chosen, user, stamp, onay), out)
    _save_enabled(chosen)
    return {"eylemler": chosen, "betik": str(path), "sha256": digest, "onay": onay}


def plan_uninstall(out: Path) -> dict:
    path, digest = write_script(uninstall_script(), out)
    # Yapılandırma burada SİLİNMEZ (E-8): sudoers/root durumu betik çalışana dek geçerli; silinirse kapı "yetki yok"
    # sanıp onay katmanını atlardı. Root durumu kalkınca `enabled()` işareti görüp yapılandırmayı sıfırlar.
    cfg = _read_config()
    if cfg.get("yetki"):
        cfg["yetki_kaldirilacak"] = True
        p = config_file()
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="")
        tmp.replace(p)
    return {"betik": str(path), "sha256": digest}


# --- çalıştırma ve durum -------------------------------------------------------------------------------------

def sudo_allows(argv: list[str]) -> bool:
    """sudoers bu TAM komutu şifresiz izinliyor mu? (`sudo -n -l <komut>`: çalıştırmaz, yalnız sorar.)"""
    if not shutil.which("sudo"):
        return False
    try:
        r = subprocess.run(["sudo", "-n", "-l", *argv], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return r.returncode == 0


def onay_required(path: str = POLICY_PATH) -> bool:
    """Root'a ait politika `"onay": "yok"` demedikçe onay gerekir (dosya yok/bozuk/okunamıyor: gerekir).
    Dosya root'a aittir; ajan (kullanıcı haklarıyla) onu değiştiremez, kullanıcı ise `kur --onaysiz` + sudo ile."""
    v = _root_state(path)  # root'a ait değil/başkası yazabiliyor/yok/bozuk: None → onay gerekir
    return v is None or v.get("onay") != "yok"


def check_reason(neden: str | None) -> str:
    """Kendini sorgulama katmanı: model NEDEN root gerektiğini somut yazmalı (ne gözlendi, ne beklenir)."""
    r = " ".join((neden or "").split())
    if len(r) < 25 or len(r.split()) < 4:
        raise YetkiError("gerekçe yetersiz: `--neden` ile somut yaz — ne gözlendi (ör. ölçülen boyut/çıktı), işlem "
                         "neyi değiştirecek, neden şimdi gerekli. En az 4 kelime, 25 karakter.")
    return r[:500]


def _plain(s: str) -> str:
    """Onay metni: zengin metin sayılmaz (`<`, `>`, `&` benzer görünen düz karaktere döner) ve gizli/denetim karakterleri
    (yön değiştirme, sıfır genişlik, ESC, satır başı) görünür koda çevrilir: görünen ile çalışan aynı olsun."""
    import unicodedata
    s = s.replace("<", "‹").replace(">", "›").replace("&", "＆")
    return "".join(f"‹U+{ord(c):04X}›" if unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp", "Cs") and c not in "\n\t" else c
                   for c in s)


def check_args(name: str, extra: list[str] | None) -> list[str]:
    """Eylem argümanları: yalnız `args` tanımlı eylem alır; paket adı biçimi ve sayısı (sarmalayıcıyla aynı kural)."""
    extra = list(extra or [])
    kind = CATALOG[name].get("args")
    if not kind:
        if extra:
            raise YetkiError(f"{name} argüman almaz (verilen: {' '.join(extra)})")
        return []
    if not extra:
        raise YetkiError(f"{name} en az bir paket adı ister: bellek yetki calistir {name} <paket …> --neden \"…\"")
    if len(extra) > EN_COK_PAKET:
        raise YetkiError(f"tek seferde en çok {EN_COK_PAKET} paket")
    bad = [a for a in extra if not _PAKET.fullmatch(a)]
    if bad:
        raise YetkiError(f"geçersiz paket adı (seçenek, depo/ön ek, yol ya da URL olamaz): {' '.join(bad)}")
    return list(dict.fromkeys(extra))


def _run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    """Önizleme komutları: zaman aşımı/çalıştırılamama ham istisna değil `YetkiError` (temiz RET) olur."""
    if kw.get("text") or kw.get("universal_newlines"):
        kw.setdefault("encoding", "utf-8")
        kw.setdefault("errors", "replace")
    try:
        return subprocess.run(cmd, **kw)
    except subprocess.TimeoutExpired:
        raise YetkiError(f"zaman aşımı: {' '.join(cmd[:3])}") from None
    except OSError as e:
        raise YetkiError(f"çalıştırılamadı: {cmd[0]} ({type(e).__name__})") from None


def paket_plani(pkgs: list[str]) -> list[tuple[str, str, str]]:
    """Kullanıcı haklarıyla (root'suz) işlem planı: (depo, ad, sürüm). Resmi olmayan depo, grup ya da sanal paket
    burada erken RET olur; kesin denetim yine root sahipli sarmalayıcıdadır."""
    env = {**os.environ, "LC_ALL": "C"}
    for p in pkgs:
        r = _run(["/usr/bin/pacman", "-Si", "--", p], capture_output=True, text=True, env=env, timeout=60)
        if r.returncode != 0:
            raise YetkiError(f"depolarda tam adıyla paket değil (grup/sanal/yok): {p}")
    r = _run(["/usr/bin/pacman", "-Sp", "--needed", "--print-format", "%r %n %v", "--", *pkgs],
                       capture_output=True, text=True, env=env, timeout=120)
    if r.returncode != 0:
        raise YetkiError(f"işlem planı çıkarılamadı: {r.stderr.strip()[:300]}")
    plan = [tuple(l.split(" ", 2)) for l in r.stdout.splitlines() if l.count(" ") >= 2]
    yabanci = sorted({f"{d}/{n}" for d, n, _ in plan if d not in RESMI_DEPOLAR})
    if yabanci:
        raise YetkiError(f"resmi olmayan depodan paket gerekiyor, kurulmaz: {', '.join(yabanci)}")
    if len(plan) > EN_COK_ISLEM:
        raise YetkiError(f"işlem çok büyük: {len(plan)} paket (sınır {EN_COK_ISLEM})")
    return plan


def yetim_plani() -> list[str]:
    """Kullanıcı haklarıyla önizleme: yetim temizliğinin -s ile birlikte GERÇEKTEN kaldıracağı paketler.
    Onay sorusunda tam liste gösterilir (2026-11-14: pencere listeyi göstermediği için fuse2 fark edilmedi)."""
    env = {**os.environ, "LC_ALL": "C"}
    r = _run(["/usr/bin/pacman", "-Qdtq"], capture_output=True, text=True, env=env, timeout=60)
    yetim = [l for l in r.stdout.split() if l and l not in YETIM_KORU]
    if not yetim:
        return []
    r = _run(["/usr/bin/pacman", "-Rnsp", "--print-format", "%n", *yetim],
                       capture_output=True, text=True, env=env, timeout=120)
    if r.returncode != 0:
        raise YetkiError(f"kaldırma planı çıkarılamadı: {r.stderr.strip()[:300]}")
    plan = [l for l in r.stdout.split() if l]
    korunan = sorted(set(plan) & set(YETIM_KORU))
    if korunan:
        raise YetkiError(f"yetim temizliği korunan paketi kaldıracaktı: {', '.join(korunan)}. Sarmalayıcı bunları "
                         "elle kuruldu işaretler; sudoers betiği eskiyse `bellek yetki kur` ile yenilenmeli.")
    if plan:
        ok, cikti = bagimlilik_denetimi(plan)
        if not ok:
            raise YetkiError(f"bağımlılık denetimi geçmedi, temizlik yapılmaz:\n{cikti}")
    return plan


def bagimlilik_denetimi(pkgs: list[str]) -> tuple[bool, str]:
    """Root sarmalayıcının ve pacman kancasının çalıştırdığı AYNI betik, kullanıcı haklarıyla (önizleme)."""
    if not pkgs:
        return True, "paket yok"
    r = _run(["/bin/sh", "-s", "--", *pkgs], input=_DENETIM, capture_output=True, text=True, timeout=600)
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def denetim_kurulu() -> dict:
    """Kurulu denetim betiği ve kanca bu sürümle aynı mı?"""
    def same(path: str, text: str) -> str:
        try:
            return "güncel" if Path(path).read_text(encoding="utf-8") == text.rstrip("\n") + "\n" else "ESKİ"
        except OSError:
            return "YOK"
    return {"betik": same(DENETIM_PATH, _DENETIM), "kanca": same(HOOK_PATH, _HOOK)}


def ask_user(name: str, neden: str, timeout: int = ONAY_TIMEOUT, extra: list[str] | None = None,
             plan: list[tuple[str, str, str]] | None = None, kaldirilacak: list[str] | None = None,
             root: Path | None = None) -> bool:
    """Kullanıcıya modelin cevaplayamayacağı bir kanaldan sorar (`ask_consent`: kendi terminali ya da Telegram).
    Zaman aşımı ve her belirsizlik RET'tir."""
    e = CATALOG[name]
    kurulacak = ""
    if plan is not None:
        rows = [f"  {d}/{n} {v}" for d, n, v in plan[:40]] + ([f"  … +{len(plan) - 40}"] if len(plan) > 40 else [])
        kurulacak = f"\nKurulacak ({len(plan)} paket, hepsi resmi depodan):\n" + "\n".join(rows) + "\n"
    if kaldirilacak is not None:
        rows = [f"  {n}" for n in kaldirilacak[:60]] + ([f"  … +{len(kaldirilacak) - 60}"] if len(kaldirilacak) > 60 else [])
        kurulacak += (f"\nKALDIRILACAK ({len(kaldirilacak)} paket; AppImage vb. paket dışı kullanıcıları "
                      f"pacman göremez, listeyi kontrol edin):\n" + "\n".join(rows) + "\n")
    text = _plain(f"bellek, ROOT yetkisiyle şu işlemi yapmak istiyor:\n\n"
                  f"Eylem: {name}\nKomut: {' '.join([*e['argv'], *(extra or [])])}\nEtkisi: {e['aciklama']}\n"
                  f"Geri alınabilir mi: {e.get('geri', 'bilinmiyor')}\n{kurulacak}\nAjanın gerekçesi:\n{neden}\n\n"
                  f"{_SORU.format(timeout=timeout)}")
    return ask_consent("bellek yetki — root onayı", text, timeout=timeout,
                       baglam={"tur": "yetki", "eylem": name, "komut": " ".join([*e["argv"], *(extra or [])])}, root=root,
                       yok_mesaji="onay alınamadı: kullanıcının terminali yok ve Telegram onayı kurulu değil. "
                                  f"Kullanıcı kendisi çalıştırabilir: ./bellek yetki calistir {name} --neden \"…\"")


_SORU = "Onaylıyor musunuz? ({timeout} sn içinde cevap gelmezse reddedilir)"




def ask_consent(baslik: str, metin: str, timeout: int | None = ONAY_TIMEOUT, *,
                yok_mesaji: str | None = None, baglam: dict | None = None, root=None) -> bool:
    """Modelin cevaplayamayacağı kanaldan onay ister. S-167: masaüstü penceresi kaldırıldı (her dağıtımda çalışmıyor,
    SSH ve uzak bağlantıyı engelliyordu). Kanallar:

    - Kullanıcının kendi terminali (SSH dahil): soru ve rastgele 4 haneli kod basılır; kod yazılınca onaylanır.
    - Telegram (`bellek uzak-onay kur` ile açıldıysa): aynı soru oradan da yanıtlanabilir; terminal varsa İLK GELEN
      KAZANIR. PIN düzeyinde Telegram ayrıca isteğe özel kod gönderir (S-146).
    - Ajan oturumu: kod sohbet ekranında gösterilir (`ekrankod`, kapı ve `bellek iste --kod`); bu fonksiyon orada
      yalnız Telegram'dan sorar, o da yoksa `YetkiError` (çağıran doğru yolu söyler).

    Zaman aşımı ve her belirsizlik RET'tir. S-150: `root` vault'unda otonom mod işin düzeyini kapsıyorsa hiçbir kanal
    sorulmaz: evet sayılır, iz yazılır (`otonom.onayla`)."""
    from . import duzey, otonom
    seviye = duzey.baglam_duzeyi(baglam)
    if root is not None and otonom.kapsar(seviye, root):
        otonom.onayla(root, baslik, metin, seviye, baglam)
        return True
    if root is not None and not _human_tty():
        from . import ekrankod
        host, oturum = ekrankod.ortam_hostu()
        if host in ekrankod.KOD_HOSTLARI:
            _ekran_kodu(root, baslik, _plain(metin), seviye, host, oturum)  # onaylıysa döner, yoksa YetkiError
            return True
    uzak = _uzak_istek(baslik, _plain(metin), baglam, root)
    try:
        if _human_tty():
            kod = f"{secrets.randbelow(10000):04d}"
            uyari = " — geri alınamayabilir" if seviye == duzey.PIN else ""
            prompt = (_plain(metin).replace("Onaylıyor musunuz?", "").rstrip()
                      + f"\n\nOnay kodu{uyari}: {kod}\nOnaylıyorsanız bu kodu yazın (başka her yanıt reddeder): ")
            satir, k = _satir_bekle(prompt + ("(Telegram'dan da yanıtlanabilir) " if uzak is not None else ""), uzak,
                                    None if timeout is None else time.monotonic() + timeout)
            return k if k is not None else bool(satir) and hmac.compare_digest(satir.strip(), kod)
        if uzak is not None:
            if not uzak.ulasma_bekle():  # fail closed: kimsenin göremediği isteği beklemek yerine açık hata
                raise YetkiError("onay mesajı Telegram'a iletilemedi (ağ ya da bot ayarı) ve terminal yok: "
                                 "kendi terminalinizde çalıştırın ya da sonra yeniden deneyin")
            sure = None if timeout is None else max(timeout, ONAY_TIMEOUT)
            return uzak.bekle(sure) is True
        raise YetkiError(yok_mesaji or "onay alınamadı: kullanıcının terminali yok ve Telegram onayı kurulu değil")
    finally:
        if uzak is not None:
            uzak.kapat("ekrandan_yanitlandi" if uzak.karar is None and not uzak.kapali else None)


class EkranKoduGerekli(YetkiError):
    """Onay kodu kullanıcıya gösterildi (ya da bekleniyor); ajan kodu kullanıcıdan isteyip komutu yeniden çalıştırır."""


def _ekran_kodu(root, baslik: str, metin: str, seviye: str, host: str, oturum: str) -> None:
    """S-167, ajan oturumu (bütün CLI'lar): kod metinde gösterilir (model de görür); onay kullanıcının kodu KENDİ
    mesajında yazmasına bağlıdır (`ekrankod.kullanici_yazdi`). Kod doğru ve kullanıcı yazmışsa ya da istek Telegram'dan
    onaylandıysa döner; yoksa `EkranKoduGerekli`/`YetkiError`."""
    from . import ekrankod, uzakonay
    a = ekrankod.genel_anahtar(os.getcwd(), baslik, metin)
    kod = os.environ.get("BELLEK_ONAY_KODU") or None
    r = ekrankod.dogrula_anahtar(Path(root), a, kod)
    if r == "bekliyor" and os.environ.get("BELLEK_ONAY_BEKLE"):
        # S-167 ek 6: bekleme turu (ön planda, en çok 50 sn); Telegram onayı ya da sohbete yazılan kod
        if ekrankod.bekle_tur(Path(root), a) == "onayli":
            r = ekrankod.dogrula_anahtar(Path(root), a, None)
        if r == "bekliyor":
            raise EkranKoduGerekli("onay henüz gelmedi: aynı komutu başına `BELLEK_ONAY_BEKLE=1 ` ekleyerek hemen "
                                   "yeniden çalıştır (istek 10 dakika geçerli)")
    if r == "tamam":
        return
    yeniden = ("komutu aynı klasörde, başına `BELLEK_ONAY_KODU=<kod> ` ekleyerek yeniden çalıştır"
               + (" (kullanıcı Telegram'dan onayladığını söylerse kodsuz yeniden çalıştır)" if uzakonay.etkin() else ""))
    if r == "yazilmadi":
        raise YetkiError("kod doğru, ama kullanıcı onu kendi mesajında yazmadı: onay kullanıcının yazmasına bağlıdır. "
                         f"Kullanıcıdan kodu KENDİSİNİN yazmasını iste, turu bitir; sonra {yeniden}")
    if r == "yanlis":
        raise YetkiError(f"onay kodu yanlış: kullanıcıdan kodu yeniden iste, sonra {yeniden}. Kodu tahmin etme")
    if r == "iptal":
        raise YetkiError("3 başarısız deneme: istek iptal edildi. Kullanıcıya sor; isterse komutu kodsuz yeniden "
                         "çalıştır (yeni kod verilir)")
    if r == "bekliyor":
        raise EkranKoduGerekli("onay henüz gelmedi: aynı komutu başına `BELLEK_ONAY_BEKLE=1 ` ekleyerek yeniden "
                               f"çalıştır (bekleme turu); kullanıcı kodu yazdıysa {yeniden}")
    kod = ekrankod.genel_ac(Path(root), a, seviye, baslik, metin, host, oturum)
    if uzakonay.etkin():
        try:
            ekrankod.telegram_bekleyici(Path(root), a)
        except OSError:
            pass
    ozet = " ".join(metin.split())
    # Plan listesi (S-215) kesilmez: kullanıcı görmediği paketi onaylamasın
    ozet = ozet if len(ozet) <= 600 or "\nPlan özeti: " in metin else ozet[:599] + "…"
    raise EkranKoduGerekli(
        f"kullanıcı onayı gerekiyor. Onay kodu: {kod}. " + ekrankod.bekleme_yonergesi(
            kod, f"what is asked ({baslik} — {ozet})", uzakonay.etkin(),
            "the same command again with `BELLEK_ONAY_BEKLE=1 ` in front",
            "the same command with `BELLEK_ONAY_KODU=<the code the user typed> ` in front",
            "if approved, the command goes on; if not yet, it fails with a message saying so: run it again (the "
            "request is valid for 10 minutes)."))


def _uzak_istek(baslik: str, text: str, baglam: dict | None, root):
    """Uzak onay etkinse bu soru için tek kullanımlık istek açar; değilse (ya da açılamazsa) None."""
    from . import uzakonay
    if not uzakonay.etkin():
        return None
    try:
        return uzakonay.istek_ac(baslik, text, baglam, root=root)
    except uzakonay.UzakOnayError as e:
        print(f"bellek: Telegram'dan sorulamıyor: {e}", file=sys.stderr)
    except OSError as e:
        print(f"bellek: uzak onay isteği açılamadı ({type(e).__name__}); yalnız ekrandan sorulacak", file=sys.stderr)
    return None


def _satir_bekle(prompt: str, uzak, son: float | None) -> tuple[str | None, bool | None]:
    """(terminalden okunan satır | None, uzak karar | None). Süre dolarsa (None, None)."""
    import select
    sys.stdout.write(prompt)
    sys.stdout.flush()
    while True:
        if son is not None and time.monotonic() >= son:
            return None, None
        if select.select([sys.stdin], [], [], 0.2)[0]:
            return sys.stdin.readline() or None, None
        if uzak is not None and not uzak.kapali:
            k = uzak.isle(0.0)
            if k is not None:
                sys.stdout.write("\n(Telegram'dan yanıtlandı)\n")
                return None, k


def _human_tty() -> bool:
    agent = ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CODEX_SANDBOX", "CODEX_THREAD_ID", "GEMINI_CLI", "OPENCODE",
             "BELLEK_AGENT")
    return sys.stdin.isatty() and sys.stdout.isatty() and not any(os.environ.get(k) for k in agent)


def status() -> list[dict]:
    on = set(enabled())
    return [{"eylem": n, "komut": " ".join(e["argv"]), "aciklama": e["aciklama"], "etkin": n in on,
             "sistemde": available(n), "sudoers": n in on and sudo_allows(e["argv"])}
            for n, e in CATALOG.items()]


def run(name: str, vault: Path | None, now: str, neden: str | None = None, timeout: int = 3600, ask=None,
        extra: list[str] | None = None, planla=None, onizle=None) -> int:
    """Etkin bir eylemi `sudo -n` ile çalıştırır; şifre istenirse SORMAZ, başarısız olur. Onay açıksa önce
    kullanıcıya sorar (`ask_user`). Onay, ret ve çalıştırma denetim satırı yazar."""
    if name not in CATALOG:
        raise YetkiError(f"katalogda yok: {name} (bilinenler: {', '.join(CATALOG)})")
    if CATALOG[name].get("ic"):
        raise YetkiError("bu ad doğrudan çalıştırılmaz: bellek yetki calistir <işlem> --cihaz <cihaz adı> --neden \"…\"")
    if name not in enabled():
        raise YetkiError(f"etkin değil: {name}. Kullanıcı `bellek yetki kur {name}` ile etkinleştirip betiği "
                         "sudo ile çalıştırmalı.")
    extra = check_args(name, extra)
    pkg = CATALOG[name].get("paket")
    if pkg and not available(name):
        raise YetkiError(f"bu sistemde komut yok: {CATALOG[name]['argv'][0]} "
                         f"(önce: bellek yetki calistir resmi-paket-kur {pkg} --neden \"…\")")
    neden = check_reason(neden)
    plan = (planla or paket_plani)(extra) if CATALOG[name].get("args") == "paket" else None
    kaldirilacak = None
    if CATALOG[name].get("onizle") == "yetim_plani":
        kaldirilacak = (onizle or yetim_plani)()
        if not kaldirilacak:
            print("yetim paket yok")
            return 0
    argv = [*CATALOG[name]["argv"], *extra]
    onay = "gerekmiyor"
    if onay_required():
        sor = ask or (lambda *a, **k: ask_user(*a, root=Path(vault) if vault is not None else None, **k))
        kw = {"kaldirilacak": kaldirilacak} if kaldirilacak is not None else {}
        if not sor(name, neden, extra=extra, plan=plan, **kw):
            if vault is not None:
                _log(Path(vault), now, name, argv, None, via="calistir", onay="reddedildi", neden=neden,
                 **({"kaldirilacak": " ".join(kaldirilacak)} if kaldirilacak else {}))
            raise YetkiError("kullanıcı onaylamadı (ya da süre doldu). Israr etme; gerekirse kullanıcıya nedenini sor.")
        onay = "onaylandi"
    try:
        r = subprocess.run(["sudo", "-n", *argv], stdin=subprocess.DEVNULL, timeout=timeout)
        rc = r.returncode
    except subprocess.TimeoutExpired:
        rc = 124
    if vault is not None:
        _log(Path(vault), now, name, argv, rc, via="calistir", onay=onay, neden=neden,
             **({"kaldirilacak": " ".join(kaldirilacak)} if kaldirilacak else {}))
    if rc == 1 and not sudo_allows(argv):
        raise YetkiError("sudoers izni yok (kurulum yapılmamış ya da eski). Kullanıcı: `bellek yetki kur` "
                         "ve üretilen betiği `sudo sh` ile çalıştırmalı.")
    return rc


def _log(vault: Path, now: str, name: str, argv: list[str], rc, via: str, session: str = "-", **extra) -> None:
    from . import audit, gate
    try:
        pol = gate.policy_sha256(vault)
    except Exception:  # noqa: BLE001 — politika okunamadı diye iz düşmesin
        pol = "unavailable"
    try:
        audit.log_event(vault, now, {"turn_id": f"yetki-{now}", "op": "yetki", "id": f"yetki:{name}",
                                     "path": " ".join(audit.log_path(vault, a) for a in argv),
                                     "content_hash": "-", "policy_sha256": pol,
                                     "rc": rc, "via": via, "session": session, **extra})
    except OSError as e:
        print(f"bellek: yetki kaydı yazılamadı: {e}", file=sys.stderr)


# --- kabuk kapısı --------------------------------------------------------------------------------------------

def _match(words: list[str], allowed: list[str]) -> str | None:
    """`sudo [-n] <komut>` kelimeleri izinli bir eylemle BİREBİR eşleşiyor mu? Eşleşen eylemin adı."""
    w = words[1:]
    while w and w[0] in ("-n", "--non-interactive"):
        w = w[1:]
    if not w or w[0].startswith("-"):
        return None
    for n in allowed:
        if n not in CATALOG:
            continue
        argv = CATALOG[n]["argv"]
        head_ok = w[0] == argv[0] or ("/" not in w[0] and w[0] == Path(argv[0]).name)
        if head_ok and (w[1:] == argv[1:] or (CATALOG[n].get("args") and w[1:])):
            return n
    return None


# fish (kullanıcı kabuğu olabilir) ve `busybox sh` da kabuktur: `echo 'sudo …' | fish` tırnakları boşaltılmadan
# denetlenir; yoksa sudo kapısı borulanan kodu görmezdi.
_PIPE_SHELL = re.compile(r"\|\s*(?:sudo\s+)?(?:\S*/)?(?:(?:ba|z|da|k)?sh|fish|busybox\s+(?:ba)?sh)(?![\w-])")
# Kabuk ayrılmış sözcükleri: `then sudo …`, `! sudo …`, `{ sudo …; }` çağrıdır (E-6).
_RESERVED = frozenset({"if", "then", "elif", "else", "fi", "do", "done", "while", "until", "for", "case", "esac",
                       "{", "}", "!", "function", "select", "coproc"})


def _sanitize(script: str, keep: bool = False) -> str:
    """Düz metin tırnaklarını (`git commit -m "sudo …"`, `echo '…'`) boşaltır; çalıştırılacak kod taşıyanları
    (`bash -c "…"`, `eval "…"`, içinde `$(` ya da ters tırnak olan) KORUR. Hata yönü: emin olunamayan tutulur."""
    def sub(m):
        s = m.group(0)
        if keep or _EXEC_BEFORE.search(script[:m.start()]) or (s[0] == '"' and ("$(" in s or "`" in s)):
            return s
        return "''"
    return _COMMENT.sub(r"\1", _QUOTED.sub(sub, script))


_LIST_SEP = re.compile(r"""'[^']*'|"(?:\\.|[^"\\])*"|(;|&&|\|\||\n)""")


def _sanitize_script(script: str) -> str:
    """Betiği komut listesi ayraçlarından (`;`, `&&`, `||`, satır sonu; tırnaklara saygılı) bölüp her öğeyi ayrı
    süzer: tırnaklar yalnız kabuğa borulanan öğede (`echo '…' | sh`) korunur (E-6); diğerleri boşaltılır."""
    out, last = [], 0
    for m in _LIST_SEP.finditer(script):
        if m.group(1) is None:
            continue
        el = script[last:m.start()]
        out += [_sanitize(el, keep=bool(_PIPE_SHELL.search(el))), m.group(1)]
        last = m.end()
    el = script[last:]
    out.append(_sanitize(el, keep=bool(_PIPE_SHELL.search(el))))
    return "".join(out)


_EXEC_WRAPPERS = frozenset({"env", "nohup", "time", "command", "exec", "builtin", "nice", "ionice", "setsid", "stdbuf",
                            "chronic", "unbuffer", "timeout", "xargs", "flock", "watch", "strace", "doas", "find"})
_VALUE_OPTS = frozenset({"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U", "-T", "--user", "--group", "--prompt",
                         "--chdir", "--chroot", "--role", "--type", "--other-user", "--host", "--close-from",
                         "--command-timeout"})


_VAR_RE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")
_ASSIGN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*")


def _expand_var(word: str, env: dict[str, str]) -> str:
    return _VAR_RE.sub(lambda m: env.get(m.group(1) or m.group(2), m.group(0)), word)


def _collect_bindings(script: str, shellgate) -> tuple[dict[str, str], dict[str, list[str]]]:
    """Betikteki değişken atamalarını (`S=…`, `export S=…`) ve `alias s=…` tanımlarını toplar."""
    env: dict[str, str] = {}
    aliases: dict[str, list[str]] = {}
    for line in script.splitlines():
        for seg in shellgate._segments(shellgate._tokens(line)):
            w = list(seg)
            while w and w[0] in _RESERVED:
                w = w[1:]
            if not w:
                continue
            if w[0] == "alias":
                for a in w[1:]:
                    if "=" in a and not a.startswith("-"):
                        k, v = a.split("=", 1)
                        toks = shellgate._tokens(v)
                        if k and toks:
                            aliases[k] = toks
                continue
            assigns = w[1:] if w[0] in ("export", "declare", "local", "readonly") else w
            if assigns and all(_ASSIGN_RE.fullmatch(x) for x in assigns):
                for x in assigns:
                    k, v = x.split("=", 1)
                    env[k] = _expand_var(v, env)
    return env, aliases


def _calls(seg: list[str], env: dict[str, str] | None = None,
           aliases: dict[str, list[str]] | None = None) -> tuple[list[list[str]], bool]:
    """Segmentteki sudo ÇAĞRILARI (her biri `sudo` ile başlayan kelime listesi) ve çözülemeyen komut adı bayrağı.
    `--tag sudo`, `grep sudo` gibi argüman geçişleri çağrı değildir; sarmalayıcı (`env`, `xargs`, `timeout`,
    `find -exec`…) başlıklı segmentte her `sudo` kelimesi çağrı sayılır (sarmalayıcı seçenekleri ayrıştırılmaz:
    emin olunamayan tutulur)."""
    env = env or {}
    aliases = aliases or {}
    w = list(seg)
    while w and (w[0] in _RESERVED or _ASSIGN_RE.fullmatch(w[0])):
        w = w[1:]
    if not w:
        return [], False
    seen_a: set[str] = set()
    while w and w[0] in aliases and w[0] not in seen_a:
        seen_a.add(w[0])
        w = [*aliases[w[0]], *w[1:]]
    w[0] = _expand_var(w[0], env)
    if "$" in w[0] or "`" in w[0]:
        return [], True
    name = lambda s: Path(s.lstrip("`")).name  # noqa: E731
    if name(w[0]) == "sudo":
        return [w], False
    if name(w[0]) == "command" and len(w) > 1 and re.fullmatch(r"-p?[vV]p?", w[1]):
        return [], False  # `command -v sudo`: yalnız nerede olduğunu söyler, çalıştırmaz
    if name(w[0]) in _EXEC_WRAPPERS:
        res: list[list[str]] = []
        unres = False
        for i, x in enumerate(w):
            if i == 0:
                continue
            ex = _expand_var(x, env)
            if ex in aliases:
                exp = [*aliases[ex], *w[i + 1:]]
                if exp and name(exp[0]) == "sudo":
                    res.append(exp)
            elif name(ex) == "sudo":
                res.append([ex, *w[i + 1:]])
            elif not _ASSIGN_RE.fullmatch(x) and not x.startswith("-") and ("$" in ex or "`" in ex):
                unres = True
        return res, unres
    return [], False


def _feeds(call: list[str]) -> bool:
    """Komuttan önceki sudo seçeneklerinde şifre besleme (`-S`, `-A`, birleşik `-nS`, `--stdin`, `--askpass`)."""
    w = call[1:]
    while w and w[0].startswith("-") and w[0] != "--":
        o, w = w[0], w[1:]
        if o.split("=")[0] in ("--stdin", "--askpass"):
            return True
        if not o.startswith("--"):
            for k, ch in enumerate(o[1:], 1):
                if ch in "ugCDhprtUT":  # değer alan harf: gerisi değerdir (`-uSam`), değer sonraki kelimede olabilir
                    if k == len(o) - 1 and w:
                        w = w[1:]
                    break
                if ch in "SA":
                    return True
            continue
        if o in _VALUE_OPTS and w:
            w = w[1:]
    return False


# Heredoc gövdesini yalnız VERİ olarak tüketen komutlar (gövde dosyaya ya da git iletisine gider, çalışmaz).
_HEREDOC_SINKS = frozenset({"cat", "tee", "git", "wc", "grep", "head", "tail", "sort", "uniq", "mkdir", "true",
                            "test", "ls", "echo", "printf", "cp", "touch"})
# Betikte bunlardan biri varsa (ör. heredoc ile yazılan dosya sonra çalıştırılır) gövdeler eskisi gibi taranır.
_RUNNERS = frozenset({"source", ".", "chmod", "ssh", "su", "runuser", "eval", "exec", "xargs", "env", "nohup",
                      "timeout", "setsid", "systemd-run", "watch", "make", "install", "crontab", "at", "batch"})


def _drop_data_heredocs(script: str) -> str:
    """Yalnız veri alan heredoc gövdelerini (`cat > a.md <<'EOF' … EOF`, `git commit -F - <<EOF`) betikten çıkarır:
    gövdedeki `sudo` metni çağrı değildir. Emin olunamayan her durumda gövde KORUNUR (eski davranış): gövde satırında
    kabuk/yorumlayıcı ya da tüketici dışı komut, tırnaksız sınırlayıcıyla `$(`/ters tırnak, betikte çalıştırıcı."""
    from . import shellgate
    if "<<" not in script:
        return script
    lines, bodies = shellgate._strip_heredocs(script.replace("\\\n", " "))
    if not bodies:
        return script

    def names(line: str) -> list[str]:
        out = []
        for seg in shellgate._segments(shellgate._tokens(line)):
            w = [t for t in seg if t not in _RESERVED and not _ASSIGN_RE.fullmatch(t)]
            if w and not (set(w[0]) <= set("<>|&;()0123456789")):
                out.append(w[0])
        return out

    calisan = []
    for line in lines:
        for n in names(line):
            b = Path(n).name or n  # Path(".").name boştur
            if n in _RUNNERS or b in _RUNNERS or b in shellgate.SHELLS or b.startswith(("python", "perl", "ruby", "node")) \
                    or (n.startswith("./") or ("/" in n and b not in _HEREDOC_SINKS)):
                calisan.append(line)
                break

    def kullanilir(i: int) -> bool:
        """Gövdenin yazıldığı dosya betikte çalıştırılıyor olabilir mi? Çalıştırıcı yoksa hayır; varsa yalnız dosyanın
        adı çalıştırıcı satırlarda hiç geçmiyor ve o satırlar dosyayı toplu (glob, dizin, boru, değişken) alamıyorsa
        hayır (S-144: `cat > README.md <<EOF … EOF; chmod 644 C.md` bir çağrı değildir)."""
        if not calisan:
            return False
        t = [x for seg in shellgate._segments(shellgate._tokens(lines[i])) if any(y.startswith("<<") for y in seg) for x in seg]
        hedef = [t[k + 1] for k, x in enumerate(t[:-1]) if shellgate._REDIR.match(x)]
        hedef += [x for x in t[t.index("tee") + 1:] if not x.startswith(("-", "<", ">", "&", "|"))] if "tee" in t else []
        adlar = [Path(h).name for h in hedef if not h.startswith("/dev/")]
        if not adlar or any("$" in a or "`" in a or not a for a in adlar) or lines[i] in calisan:
            return True
        return any(a in c or any(ch in c for ch in "*?$`|{") for a in adlar for c in calisan)

    kept: list[str] = []
    for i, line in enumerate(lines):
        kept.append(line)
        if i not in bodies:
            continue
        quoted = all(m.group(2) for m in shellgate._HEREDOC.finditer(line))
        data = (not _PIPE_SHELL.search(line) and all(Path(n).name in _HEREDOC_SINKS for n in names(line))
                and (quoted or not any("$(" in b or "`" in b for b in bodies[i])) and not kullanilir(i))
        # Bitiş satırı da yazılır: yoksa sonraki çözümleme gövdeyi betiğin sonuna dek uzatır.
        for b, m in zip(bodies[i], shellgate._HEREDOC.finditer(line)):
            kept += [m.group(3)] if data else [b, m.group(3)]
    return "\n".join(kept)


_YONLENDIRME = re.compile(r"\d*[<>]+&?\d*|\d+|/dev/null")


def _adlar(line: str) -> list[str]:
    from . import shellgate
    return [Path(w[0]).name for seg in shellgate._segments(shellgate._tokens(line))
            if (w := shellgate._unwrap([t for t in seg if t != "<<"]))]


def _heredoc_sahipleri(line: str) -> list[list[str]]:
    """Satırdaki her `<<` için, o heredoc'u alan boru hattındaki programların adları (sırayla). Boru hattı `|` ile
    bağlı komutlardır; `&&`, `||`, `;`, `&` ayrı komut başlatır."""
    from . import shellgate
    hatlar, cur = [], []
    for t in shellgate._tokens(line):
        if t and set(t) <= shellgate._OPS and not shellgate._REDIR.match(t) and t not in ("<", "<<", "<<<", "<<-", "<>"):
            if t in ("|", "|&"):
                cur.append("|")
                continue
            hatlar.append(cur)
            cur = []
        else:
            cur.append(t)
    hatlar.append(cur)
    out = []
    for h in hatlar:
        segs, seg = [], []
        for t in h + ["|"]:
            if t == "|":
                segs.append(seg)
                seg = []
            else:
                seg.append(t)
        adlar = [Path(w[0]).name for x in segs if (w := shellgate._unwrap([t for t in x if t not in ("<<", "<<-")]))]
        out += [adlar] * sum(t in ("<<", "<<-") for t in h)
    return out


def _python_c(script: str) -> tuple[set[str], list[str]]:
    """`python -c KOD` (S-162): kod çözümlenebiliyorsa (`pykod`) içindeki metin çağrı değildir; yalnız kodun GERÇEKTEN
    başlattığı alt süreçler döner. Dönüş: (güvenli kod metinleri, sudo içeren alt süreç komutları). Opak ya da
    çözümlenemeyen kod güvenli sayılmaz: eskisi gibi metin olarak taranır."""
    import shlex

    from . import pykod, shellgate
    guvenli, alt = set(), []
    if "-c" not in script or "python" not in script:
        return guvenli, alt
    for line in script.splitlines():
        for seg in shellgate._segments(shellgate._tokens(line)):
            w = shellgate._unwrap(list(seg))
            if not w or not Path(w[0]).name.startswith("python") or "-c" not in w[1:-1]:
                continue
            kod = w[w.index("-c", 1) + 1]
            s = pykod.incele(kod)
            if s is None or s.kodlar or s.opak:
                continue
            guvenli.add(kod)
            alt += [shlex.join(a) for a, _d in s.argvler] + [m for m, _d in s.betikler]
    return guvenli, [a for a in alt if "sudo" in a.replace("'", "").replace('"', "").replace("\\", "")]


def _tirnaksiz(q: str) -> str | None:
    import shlex
    try:
        w = shlex.split(q)
    except ValueError:
        return None
    return w[0] if len(w) == 1 else None


def _python_ayikla(script: str) -> tuple[str, list[str]]:
    """Python heredoc gövdelerini betikten çıkarır; yerine kodun GERÇEKTEN başlattığı alt süreç komutlarını döndürür
    (S-144). Koddaki metin (`s.replace('… sudo …')`, dosyaya yazılan belge) çağrı değildir. Çözümlenemeyen ya da opak
    (`exec`, `getattr`) kod eskisi gibi betikte kalır ve satır satır taranır."""
    import shlex

    from . import pykod, shellgate
    if "<<" not in script or "python" not in script:
        return script, []
    lines, bodies = shellgate._strip_heredocs(script.replace("\\\n", " "))
    kalan, alt = [], []
    for i, line in enumerate(lines):
        kalan.append(line)
        if i not in bodies:
            continue
        sahipler = _heredoc_sahipleri(line)
        for j, (b, m) in enumerate(zip(bodies[i], shellgate._HEREDOC.finditer(line))):
            # S-162: gövdeyi yalnız onu alan boru hattının programları okur; aynı satırdaki `sed … &&` gibi ayrı
            # komutlar gövdeyi görmez. `<<` sayısı tutmazsa eskisi gibi satırın bütün programlarına bakılır.
            adlar = sahipler[j] if len(sahipler) == len(bodies[i]) else [a for x in sahipler for a in x] or _adlar(line)
            s = pykod.incele(b) if len(adlar) and all(a.startswith("python") or a in _HEREDOC_SINKS | {"cd", "set"}
                                                      for a in adlar) and not _PIPE_SHELL.search(line) else None
            if s is None or s.kodlar or s.opak:
                kalan += [b, m.group(3)]
                continue
            kalan.append(m.group(3))
            alt += [shlex.join(w) for w, _d in s.argvler] + [m for m, _d in s.betikler]
    return "\n".join(kalan), [a for a in alt if "sudo" in a.replace("'", "").replace('"', "").replace("\\", "")]


def check(script: str | None, allowed: list[str] | None = None,
          direct_ok: bool = True) -> tuple[str | None, list[str]]:
    """Kabuk betiğindeki sudo kullanımı. Dönüş: (RET gerekçesi ya da None, eşleşen eylemler).

    Şifre besleme her zaman RET. `allowed` boş değilse (yetki etkin) her sudo çağrısı izinli bir eylemle birebir
    eşleşmeli; eşleşmeyen ya da çözümlenemeyen (çalıştırılacak tırnaklı kod: `bash -c "…"`, `eval '…'`) tek çağrı
    bütün komutu reddeder. Komut ikamesi (`$(…)`, ters tırnak) ve heredoc gövdeleri ayrıca taranır."""
    # Tırnak/ters bölü ile bölünmüş ad (`s''udo`, `su\\do`) kabukta `sudo` olur: ön süzgeç bunları atmış halde bakar.
    plain = script.replace("'", "").replace('"', "").replace("\\", "") if script else ""
    if not script or ("sudo" not in plain and "SUDO_ASKPASS" not in script):
        return None, []
    from . import shellgate
    script, alt = _python_ayikla(_drop_data_heredocs(script))
    guvenli, alt_c = _python_c(script)
    alt += alt_c
    for a in alt:  # python'un çalıştırdığı alt süreçler: kabuk komutu gibi denetlenir
        red, _ = check(a, allowed, direct_ok)
        if red:
            return red, []
    clean = _sanitize_script(script)
    hidden = [m.group(0) for m in _QUOTED.finditer(clean) if _SUDO.search(m.group(0))
              and not (guvenli and _tirnaksiz(m.group(0)) in guvenli)]
    env, aliases = _collect_bindings(script, shellgate)
    calls: list[list[str]] = []
    unresolvable = False
    pending = clean.splitlines()
    for _ in range(64):  # ikame içi ikame: sınırlı derinlik
        if not pending:
            break
        nxt = []
        for line in pending:
            for seg in shellgate._segments(shellgate._tokens(line)):
                found, unres = _calls(seg, env, aliases)
                calls += found
                unresolvable = unresolvable or unres
            nxt += shellgate._substitutions(line)
        pending = nxt
    feed = (_ASKPASS_ENV.search(clean) or any(_feeds(c) for c in calls) or any(_FEED.search(h) for h in hidden))
    if feed:
        return ("Feeding a password to sudo (-S/--stdin, -A/--askpass, SUDO_ASKPASS) is forbidden: the agent never "
                "gets the password. Do instead: (1) run `./bellek yetki durum` to see the allowed maintenance actions; "
                "(2) if the action is not listed, suggest the user run `! sudo <command>` themselves."), []
    if not allowed or (not calls and not hidden and not unresolvable):
        return None, []
    matched, bad, direct = [], bool(hidden) or unresolvable, False
    for c in calls:
        rest = [o for o in c[1:] if o not in ("-n", "--non-interactive")]
        # `-l/--list` komut verilse de yalnız sorgular; `-k/-K/-V` ise YALNIZCA tek başına zararsızdır:
        # `sudo -k KOMUT` KOMUTU çalıştırır (yalnız önbelleği yok sayar), izin listesini/onayı atlatırdı.
        if rest and (rest[0] in _LIST_ONLY or (rest[0] in _HARMLESS and len(rest) == 1)):
            continue
        # `sudo -n true` şifresiz yetki var mı diye YOKLAR (ölçümdeki retlerin 2'si); hiçbir şey değiştirmez.
        if [x for x in rest if not _YONLENDIRME.fullmatch(x)] == ["true"] and len(rest) < len(c[1:]):
            continue
        n = _match(c, allowed)
        if n and direct_ok and not CATALOG[n].get("ic"):
            matched.append(n)
        elif n:
            direct = True
        else:
            bad = True
    if direct and not bad:
        return ("The approval layer is on: do not run root actions with sudo directly. Run `./bellek yetki calistir "
                "<action> --neden \"<what you observed, what will change, why now>\"` instead; the user approves it "
                "on the desktop."), []
    if not bad:
        return None, matched
    return ("This sudo command is not on the bellek yetki allow-list. Run allowed maintenance actions with "
            f"`./bellek yetki calistir <action>` (enabled: {', '.join(allowed)}). If another root action is needed, do "
            "NOT try it yourself: suggest the user run `! sudo <command>` themselves."), []
