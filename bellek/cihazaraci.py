"""Cihaz parola aracısı (S-210): başka bir cihazdaki SABİT yönetim komutunu, saklı parolayla ama parolayı kimseye
göstermeden çalıştırır.

Bu metin `bellek yetki kur … cihaz-araci` ile root'a ait tek dosya olarak kurulur (`metin()`); sudoers onu yalnız argümansız
çağırmaya izin verir. İstek standart girdiden JSON gelir, yanıt JSON döner. Ajan şunları yapamaz:

- parolayı okumak: anahtar kasasındaki kayıt mühürlüdür, açan anahtar root'a aittir (`DIZIN`, 0600);
- parolayı başka yere göndertmek: hedef, host anahtarı ve izinli işlemler mührün İÇİNDEDİR;
- başka komut çalıştırtmak: yalnız aşağıdaki `UZAK` katalogu çalışır, metni bu dosyadadır;
- iptali boşa düşürmek: bir cihaz adının geçerli TEK mührü root dosyasındadır (`gecerli`, S-213), kullanıcının listesinde değil.

Parola yalnız `ssh`in standart girdisine yazılır (uzaktaki `sudo -S` okur); argümana, ortama, dosyaya, günlüğe girmez.
Onay sormak bu dosyanın işi DEĞİLDİR (`cihazparola.calistir`): aracı katalogu ve hedefi zorlar, onayı zorlamaz."""

from __future__ import annotations

import base64
import contextlib
import fnmatch
import hashlib
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time

# <yalniz-paket>
from . import sifre
from .sifre import SifreHata, ac, acik_anahtar, anahtar_cifti, b64, b64c

# </yalniz-paket>
SURUM = 1
AMAC = b"cihaz-parola araci"
DIZIN = "/etc/bellek-cihaz-araci"
SSH, SSH_KEYGEN = "/usr/bin/ssh", "/usr/bin/ssh-keygen"
ISTEK_AZAMI, CIKTI_AZAMI = 64 * 1024, 256 * 1024
O_BINARY = getattr(os, "O_BINARY", 0)
SURE_SN = 3600
YUK_BOY = 1024                      # mühür boyu parola uzunluğunu ele vermesin
PAROLA_EN_AZ, PAROLA_EN_COK = 6, 256
ROOT_AZAMI = 1 << 20                # okunan root dosyası; iptal listesi bunu aşamaz (31 bin kayıttan çok)
KAYIT_AZAMI = 200                   # root deposundaki kayıt sayısı: aracıyı çağıran diski dolduramasın
SINA_SURE_SN, RED_AZAMI, RED_SN = 60, 2, 900   # kayıttan önce deneme: hesap başına 15 dakikada en çok 2 yanlış parola
SINA_HESAP_AZAMI = 1000
KIMLIK_RE = re.compile(r"[0-9a-f]{32}")
CIHAZ_RE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,31}")   # kasadaki cihaz kimliği (`cihaz.ID_RE`, misafir etiketi)
AD_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,31}")
KULLANICI_RE = re.compile(r"[a-z_][a-z0-9_.-]{0,31}")
ADRES_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,252}[A-Za-z0-9])?|[0-9a-fA-F:]*:[0-9a-fA-F:]+(?:%[A-Za-z0-9]{1,15})?")
HOST_RE = re.compile(r"ssh-ed25519 [A-Za-z0-9+/]{68}")
BIRIM_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9@._-]{0,99}\.service")
# Yeniden başlatmak bunlarda BAŞLATMAKTIR: cihaz kapanır, uyur ya da parolasız root kabuğu açılır. PIN düzeyi böyle aşılmasın.
YASAK_BIRIM = ("*poweroff*", "*reboot*", "*shutdown*", "*kexec*", "*suspend*", "*hibernate*", "*hybrid-sleep*", "systemd-halt*",
               "systemd-exit*", "debug-shell*", "console-shell*", "emergency*", "rescue*", "initrd-*",
               "apt-daily*", "dnf-automatic*", "dnf5-automatic*", "*offline-update*", "system-update*")   # toplu güncelleme PIN işidir

# S-215: Debian'da resmi depodan paket kurma ve yetim temizliği (`yetki.CATALOG`daki pacman eylemlerinin karşılığı). İki adımdır:
# `…-plan` yalnız hesaplar ve planın özetini basar, asıl işlem o özeti ister; plan bu arada değiştiyse hiçbir şey yapmaz.
APT_PAKET, APT_KUR_AZAMI, APT_YETIM_AZAMI = 10, 250, 100
APT_PAKET_RE = re.compile(r"[a-z0-9][a-z0-9+.-]{0,98}[a-z0-9+.]")   # sondaki `-` apt için "kaldır" demektir
OZET_RE = re.compile(r"[0-9a-f]{64}")
# Kaldırılırsa paket yöneticisinin göremediği şeyleri kıran paketler (`yetki.YETIM_KORU`nun Debian adları); çalışan çekirdek ayrıca eklenir.
APT_KORU = ("fuse", "fuse3", "libfuse2", "libfuse2t64", "libfuse3-*", "squashfuse", "libsquashfuse*", "libappimage*", "flatpak",
            "xdg-desktop-portal*", "pinentry-*", "gnupg", "gpg", "gpg-agent", "sudo", "firmware-*", "openssh-server", "bubblewrap")
# umask 077: denetim root'un dosyalarından satır kopyalar. Paket betikleri çalışmadan hemen önce 022'ye dönülür.
_APT_BAS = r'''set -euf; umask 077; unset APT_CONFIG; export LC_ALL=C PATH=/usr/sbin:/usr/bin:/sbin:/bin DEBIAN_FRONTEND=noninteractive
ret() { echo "RET: $*"; exit 3; }
[ -x /usr/bin/apt-get ] && [ -r /etc/os-release ] || ret "bu cihazda apt yok"
. /etc/os-release
[ "${ID:-}" = debian ] || ret "bu işlem yalnız Debian içindir (bu cihaz: ${ID:-bilinmiyor})"
case "${VERSION_CODENAME:-}" in bookworm|trixie) ;; *) ret "desteklenmeyen Debian sürümü: ${VERSION_CODENAME:-bilinmiyor}" ;; esac
t=$(mktemp -d /var/tmp/bellek-apt.XXXXXX) || ret "geçici dizin açılamadı"
trap 'rm -rf "$t"' EXIT
trap 'exit 3' HUP INT TERM
'''
_APT_SON = r'''ozet=$(sha256sum < "$t/ozetlenen"); ozet=${ozet%% *}
if [ "$kip" = plan ]; then sed 's/^/PLAN /' "$t/plan"; echo "OZET $ozet"; exit 0; fi
[ "$ozet" = "$beklenen" ] || ret "plan onaydan sonra değişti; hiçbir şey yapılmadı, işlemi yeniden isteyin"
'''
# Cihazın kendi kaynak listesi KULLANILMAZ: üçüncü taraf depo kendini "Debian" diye tanıtabilir. contrib/non-free yok: kurarken dışarıdan
# dosya indiren paketler oradadır. Yükseltme ve kaldırma gerektiren plan RET.
_APT_KUR = r'''A=/usr/share/keyrings/debian-archive-keyring.gpg
[ -f "$A" ] || ret "Debian arşiv anahtarı yok ($A)"
[ "$#" -ge 1 ] && [ "$#" -le __PAKET__ ] || ret "bir ile __PAKET__ arasında paket adı gerekir"
mkdir -p "$t/lists/partial"
chmod 711 "$t" "$t/lists"   # apt indirmeyi `_apt` hesabıyla yapar; burada root dosyası yok
umask 022   # cihazın apt kancaları da olağan izinle çalışsın
for k in "debian $VERSION_CODENAME" "debian $VERSION_CODENAME-updates" "debian-security $VERSION_CODENAME-security"; do
  echo "deb [signed-by=$A] http://deb.debian.org/$k main non-free-firmware"
done > "$t/kaynak.list"
O="-o Dir::Etc::SourceList=$t/kaynak.list -o Dir::Etc::SourceParts=/dev/null -o Dir::State::Lists=$t/lists/ -o Dir::Cache::pkgcache= -o Dir::Cache::srcpkgcache= -o APT::Get::AllowUnauthenticated=false -o Acquire::AllowInsecureRepositories=false -o Acquire::AllowWeakRepositories=false -o Acquire::AllowDowngradeToInsecureRepositories=false -o Acquire::Check-Valid-Until=true -o DPkg::Lock::Timeout=120"
K="--no-install-recommends --no-install-suggests --no-remove --no-upgrade"
/usr/bin/apt-get $O -qq --error-on=any update > "$t/gunluk" 2>&1 || ret "Debian deposu okunamadı: $(tail -c 400 "$t/gunluk")"
for p in "$@"; do
  /usr/bin/apt-cache $O policy -- "$p" > "$t/aday"
  a=$(sed -n 's/^  Candidate: //p' "$t/aday")
  [ "$(head -n 1 "$t/aday")" = "$p:" ] && [ -n "$a" ] && [ "$a" != "(none)" ] || ret "Debian deposunda tam bu adla paket yok (sanal ad, grup ya da başka depo olabilir): $p"
done
/usr/bin/apt-get $O $K -s install -- "$@" > "$t/sim" 2>&1 || ret "kurulum planı çıkmadı: $(tail -c 600 "$t/sim")"
! grep -q '^Remv ' "$t/sim" || ret "bu kurulum paket kaldırırdı: $(sed -n 's/^Remv \([^ ]*\).*/\1/p' "$t/sim" | tr '\n' ' ')"
! grep -Eq '^Inst [^ ]+ \[' "$t/sim" || ret "bu kurulum kurulu paketleri yükseltirdi (önce apt-guncelle): $(sed -n 's/^Inst \([^ ]*\) \[.*/\1/p' "$t/sim" | tr '\n' ' ')"
sed -n 's/^Inst \([^ ]*\) (\([^ ]*\) .*/\1 \2/p' "$t/sim" | sort > "$t/plan"
n=$(wc -l < "$t/plan")
[ "$n" = "$(grep -c '^Inst ' "$t/sim" || true)" ] || ret "kurulum planı okunamadı"
[ "$n" -gt 0 ] || { echo "hepsi zaten kurulu: $*"; exit 0; }
[ "$n" -le __AZAMI__ ] || ret "işlem çok büyük: $n paket (sınır __AZAMI__)"
{ echo "kur $*"; cat "$t/plan"; } > "$t/ozetlenen"
''' + _APT_SON + r'''# Kilit beklenmez: beklerken başka bir apt işi planı eskitebilir
/usr/bin/apt-get $O $K -y -q -o DPkg::Lock::Timeout=0 -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold install -- "$@" || ret "apt kurulumu tamamlayamadı (başka bir paket işi sürüyor olabilir)"
for p in "$@"; do
  case "$(dpkg-query -W -f '${db:Status-Abbrev}' -- "$p" 2>/dev/null)" in *ii*) ;; *) ret "kurulum bitti ama paket kurulu görünmüyor: $p" ;; esac
done
echo "kuruldu ($n paket): $*"
'''
# Paket dışı kullanıcıları (AppImage, ~/.local/bin, /opt, systemd/cron/.desktop girdileri) apt göremez: `yetki._DENETIM`in Debian karşılığı.
# Kütüphane adı dosyada düz metin olarak aranır: `dlopen` edeni de yakalar, fazladan engel güvenli yöndür.
_APT_YETIM = r'''O="-o APT::AutoRemove::RecommendsImportant=true -o APT::AutoRemove::SuggestsImportant=true -o APT::Get::Purge=false -o DPkg::Lock::Timeout=120"
koru() { case "$1" in __KORU__) return 0 ;; esac; case "$1" in "linux-image-$(uname -r)"|"linux-image-$(uname -r)-unsigned") return 0 ;; esac; return 1; }
sim() {
  /usr/bin/apt-get $O "$@" -s autoremove > "$t/sim" 2>&1 || ret "kaldırma planı çıkmadı: $(tail -c 600 "$t/sim")"
  ! grep -q '^Inst ' "$t/sim" || ret "temizlik paket kurar ya da yükseltirdi; durduruldu"
  sed -n 's/^\(Remv\|Purg\) \([^ ]*\) \[\([^]]*\)\].*/\2 \3/p' "$t/sim" | sort -u > "$t/plan"
  [ "$(wc -l < "$t/plan")" = "$(grep -c '^\(Remv\|Purg\) ' "$t/sim" || true)" ] || ret "kaldırma planı okunamadı"
}
sim
: > "$t/korunan"
while read -r p v; do if koru "${p%%:*}"; then echo "$p" >> "$t/korunan"; fi; done < "$t/plan"
if [ -s "$t/korunan" ]; then
  cp /var/lib/apt/extended_states "$t/durum"
  /usr/bin/apt-mark -o Dir::State::extended_states="$t/durum" manual $(cat "$t/korunan") > /dev/null || ret "koruma planlanamadı"
  sim -o Dir::State::extended_states="$t/durum"
  while read -r p v; do ! koru "${p%%:*}" || ret "korunan paket kaldırılacaktı: $p"; done < "$t/plan"
fi
n=$(wc -l < "$t/plan")
[ "$n" -gt 0 ] || { echo "yetim paket yok"; exit 0; }
[ "$n" -le __AZAMI__ ] || ret "işlem çok büyük: $n paket (sınır __AZAMI__)"
: > "$t/engel"
dpkg -L $(cut -d' ' -f1 "$t/plan") > "$t/dosya" || ret "paket dosyaları okunamadı"
# Boru yok: `sed` hata verirse `set -e` durdurur, boş liste "engel yok" sayılmaz
sed -n 's#.*/\([^/]*\.so\(\.[0-9.]*\)\{0,1\}\)$#\1#p' "$t/dosya" > "$t/lib"
sed -n 's#^\(/usr\)\{0,1\}/\(s\{0,1\}bin\|games\)/\([A-Za-z0-9+._@-]*\)$#\3#p' "$t/dosya" > "$t/bin"
# Debian alternatives: `/usr/bin/java` pakete ait değildir, pakete giden bağdır
find /etc/alternatives -type l -printf '%l %f\n' > "$t/alt"
awk 'NR==FNR { d[$0]=1; next } ($1 in d) && $2 ~ /^[A-Za-z0-9+._@-]+$/ { print $2 }' "$t/dosya" "$t/alt" >> "$t/bin"
grep -vE '^/(usr/)?(s?bin|games|share/(doc|man|locale|lintian))/' "$t/dosya" > "$t/yol0" || [ "$?" -eq 1 ]
while IFS= read -r y; do if [ -f "$y" ]; then printf '%s\n' "$y"; fi; done < "$t/yol0" > "$t/yol"
# Okuma hatası "temiz" sayılmaz: hepsi `hata`da toplanır ve temizliği durdurur
: > "$t/hata"
getent passwd > "$t/hesap"
[ ! -d /home ] || find -H /home -mindepth 1 -maxdepth 1 -xtype d > "$t/evler0" 2>> "$t/hata" || true
echo /root >> "$t/evler0"
awk -F: '$3 >= 1000 && $3 < 60000 && $6 != "/" { print $6 }' "$t/hesap" >> "$t/evler0"
sort -u "$t/evler0" > "$t/evler"
# Dosya listesi; kaldırılacak paketlerin kendi dosyaları çıkarılır. Dosyaya giden bağlar da listelenir (-perm bağda hep geçer).
bul() {
  d=$1; shift
  if [ -e "$d" ]; then find -H "$d" "$@" 2>> "$t/hata" || true; return 0; fi
  stat -L -- "$d" 2>&1 > /dev/null | grep -vE 'No such file or directory$|Not a directory$' >> "$t/hata" || true   # erişilemeyen "yok" değildir
}
ayikla() { grep -vxF -f "$t/dosya" "$1" > "$1.son" || [ "$?" -eq 1 ]; tr '\n' '\0' < "$1.son" > "$1"; }
{ echo /opt; echo /usr/local; while IFS= read -r h; do for d in .local/bin .local/lib .local/opt bin opt Applications; do echo "$h/$d"; done; done < "$t/evler"; } > "$t/dizin"
while IFS= read -r d; do bul "$d" -maxdepth 2 -type l -xtype d; done < "$t/dizin" > "$t/bagli"
cat "$t/bagli" >> "$t/dizin"
if [ -s "$t/lib" ]; then
  while IFS= read -r d; do bul "$d" -maxdepth 6 \( -type f -o -type l -xtype f \) \( -perm -u+x -o -name '*.so*' \) -size -600M; done < "$t/dizin" > "$t/program"
  ayikla "$t/program"
  xargs -0 -r grep -laF -f "$t/lib" -- < "$t/program" > "$t/bulunan" 2>> "$t/hata" || true
  sed 's/$/: kaldırılacak bir kütüphaneyi kullanıyor (paket dışı program)/' "$t/bulunan" >> "$t/engel"
fi
{
  for d in /usr/local/bin /usr/local/sbin; do bul "$d" -maxdepth 1 \( -type f -o -type l -xtype f \) -size -1024k; done
  while IFS= read -r h; do for d in .local/bin bin; do bul "$h/$d" -maxdepth 1 \( -type f -o -type l -xtype f \) -size -1024k; done; done < "$t/evler"
  bul /opt -maxdepth 4 \( -type f -o -type l -xtype f \) -perm -u+x -size -1024k
  for d in /etc/systemd/system /var/spool/cron /etc/crontab /etc/cron.d /etc/cron.hourly /etc/cron.daily /etc/cron.weekly /etc/cron.monthly /etc/rc.local; do
    bul "$d" -maxdepth 4 \( -type f -o -type l -xtype f ! -lname '/usr/lib/systemd/*' ! -lname '/lib/systemd/*' \)
  done
} > "$t/betik"
while IFS= read -r h; do
  for d in .local/share/applications .config/autostart .config/systemd/user; do bul "$h/$d" -maxdepth 4 \( -type f -o -type l -xtype f \); done
done < "$t/evler" > "$t/girdi"
ayikla "$t/betik"; ayikla "$t/girdi"
# `#!` satırı kalır, yorumlar düşer
xargs -0 -r grep -IHvE '^[[:space:]]*#([^!]|$)' -- < "$t/betik" > "$t/kaynak" 2>> "$t/hata" || true
xargs -0 -r grep -IHE '^(Exec|TryExec|Exec(Start|Stop|Reload|Condition)[A-Za-z]*)=' -- < "$t/girdi" >> "$t/kaynak" 2>> "$t/hata" || true
for d in /usr/local/bin /usr/local/sbin; do bul "$d" -maxdepth 1 -type l -printf '%p:%l\n'; done >> "$t/kaynak"
while IFS= read -r h; do for d in .local/bin bin; do bul "$h/$d" -maxdepth 1 -type l -printf '%p:%l\n'; done; done < "$t/evler" >> "$t/kaynak"
[ ! -s "$t/hata" ] || ret "bağımlılık denetimi tamamlanamadı, bazı dosyalar okunamadı; hiçbir paket kaldırılmadı: $(head -c 400 "$t/hata")"
sed 's/^[^:]*://' "$t/kaynak" > "$t/satir"
bildir() { y=${2%%:*}; [ -z "$y" ] || echo "$1 kullanılıyor: $(sed -n "${y}s/:.*//p" "$t/kaynak")" >> "$t/engel"; }
while IFS= read -r b; do
  k=$(printf '%s' "$b" | sed 's/[.+]/[&]/g')
  s=$(grep -anE -m1 "(^|[^A-Za-z0-9._+-])$k([^A-Za-z0-9._+-]|\$)" "$t/satir" || [ "$?" -eq 1 ])   # ayrı atama: hata `set -e`ye ulaşsın
  bildir "$b komutu" "$s"
done < "$t/bin"
if [ -s "$t/yol" ]; then
  sed 's#^/usr/#/#' "$t/yol" > "$t/yol2"   # birleşik /usr: `/lib/x` ile `/usr/lib/x` aynı dosyadır
  s=$(grep -anF -m1 -f "$t/yol2" "$t/satir" || [ "$?" -eq 1 ])
  bildir "kaldırılacak bir paketin dosyası" "$s"
fi
if [ -s "$t/engel" ]; then echo "RET: bağımlılık denetimi geçmedi, hiçbir paket kaldırılmadı:"; head -n 40 "$t/engel" | sed 's/^/  - /'; exit 3; fi
{ echo yetim; cat "$t/plan"; echo korunan; cat "$t/korunan"; } > "$t/ozetlenen"
[ "$kip" != plan ] || sed 's/^/KORUNAN /' "$t/korunan"
''' + _APT_SON + r'''umask 022
cp "$t/plan" "$t/onayli"
if [ -s "$t/korunan" ]; then /usr/bin/apt-mark manual $(cat "$t/korunan") || ret "korunan paketler işaretlenemedi"; fi
sim
cmp -s "$t/plan" "$t/onayli" || ret "plan son anda değişti; hiçbir paket kaldırılmadı"
# `autoremove` değil: yalnız onaylanan adlar. Biri artık gerekliyse ya da paket kilidi doluysa dpkg reddeder.
dpkg --remove -- $(cut -d' ' -f1 "$t/plan") || ret "paketlerin hepsi kaldırılamadı (başka bir paket işi sürüyor olabilir)"
echo "kaldırıldı ($n paket)"
'''


def _apt(kip: str, govde: str, azami: int) -> str:
    bas = 'kip=plan; set -f; set -- $1\n' if kip == "plan" else 'kip=yap; set -f; set -- $1; beklenen=${1:-yok}; [ "$#" -eq 0 ] || shift\n'
    return (bas + _APT_BAS + govde).replace("__AZAMI__", str(azami)).replace("__PAKET__", str(APT_PAKET)).replace("__KORU__", "|".join(APT_KORU))


# Düzey (`duzey.py` adları): dar ve geri alınır iş "dugme", yalnız okuyan "onaysiz", geniş ya da geri alınamaz iş "pin".
# Betikler sabittir; tek değişken `$1`dir ve yalnız `arg` tanımlı işlemde vardır. Kabuk, düzenleyici ve dosya kopyalama
# bilinçli olarak YOK: keyfi root kodu yolu açar. Paket adı alan tek iş `apt-kur`dur (S-215): yalnız Debian'ın kendi deposu.
UZAK = {
    "dene": {"betik": "exit 0", "duzey": "onaysiz", "aciklama": "parolanın çalıştığını dener; hiçbir şey değiştirmez",
             "geri": "gerekmez: değişiklik yok"},
    "gunluk-hata": {"betik": "exec /usr/bin/journalctl -p err -b -n 200 --no-pager -q", "duzey": "onaysiz",
                    "aciklama": "bu açılıştaki son 200 sistem hatasını okur", "geri": "gerekmez: yalnız okur"},
    "servis-yeniden-baslat": {"betik": 'u=$(/usr/bin/systemctl show -p Id --value -- "$1"); d=$(/usr/bin/systemctl show -p ActiveState --value -- "$1"); '
                                       't=$(/usr/bin/systemctl show -p Type --value -- "$1"); '
                                       '[ "$u" = "$1" ] || { echo "takma ad; servisin asıl adını yazın: $u"; exit 3; }; '
                                       'case "$d" in active|activating|reloading|failed) ;; *) echo "servis çalışmıyor ($d); durmuş servis başlatılmaz"; exit 3;; esac; '
                                       '[ "$d" = active ] || [ -n "$t" -a "$t" != oneshot ] || { echo "tek seferlik iş ($d); bu işlemle başlatılmaz"; exit 3; }; '
                                       'exec /usr/bin/systemctl restart -- "$1"', "duzey": "dugme", "arg": "birim",
                              "aciklama": "çalışan ya da hata vermiş tek bir sistem servisini yeniden başlatır",
                              "geri": "evet: servis yeniden açılır, o anki bağlantıları kopar"},
    "apt-temizle": {"betik": "exec /usr/bin/apt-get clean", "duzey": "dugme",
                    "aciklama": "indirilmiş paket dosyalarını siler (Debian/Ubuntu)", "geri": "kısmen: gerekirse yeniden indirilir"},
    "pacman-temizle": {"betik": "exec /usr/bin/paccache -rk1", "duzey": "dugme",
                       "aciklama": "paket önbelleğinde yalnız son sürümü bırakır (Arch)", "geri": "kısmen: gerekirse yeniden indirilir"},
    "apt-guncelle": {"betik": "set -e; export DEBIAN_FRONTEND=noninteractive; /usr/bin/apt-get -o DPkg::Lock::Timeout=120 update; "
                              "exec /usr/bin/apt-get -y -o DPkg::Lock::Timeout=120 -o Dpkg::Options::=--force-confdef "
                              "-o Dpkg::Options::=--force-confold upgrade",
                     "duzey": "pin", "aciklama": "BÜTÜN paketleri günceller (Debian/Ubuntu); değiştirdiğiniz ayar dosyaları korunur",
                     "geri": "hayır: eski sürüme toplu dönüş yok"},
    "apt-kur-plan": {"betik": _apt("plan", _APT_KUR, APT_KUR_AZAMI), "duzey": "onaysiz", "arg": "paket", "izin": "apt-kur",
                     "aciklama": "apt-kur ne kurardı, yalnız hesaplar (Debian)", "geri": "gerekmez: hiçbir şey kurulmaz"},
    "apt-kur": {"betik": _apt("yap", _APT_KUR, APT_KUR_AZAMI), "duzey": "dugme", "arg": "paket", "plan": "apt-kur-plan",
                "komut": "apt-get install --no-install-recommends --no-remove --no-upgrade (yalnız deb.debian.org, Debian arşiv anahtarıyla)",
                "aciklama": "YALNIZ Debian'ın resmi, imzalı deposundan adı verilen paketleri kurar; kaldırma ve yükseltme yok. Paketin "
                            "servisi varsa Debian onu kendiliğinden başlatabilir",
                "geri": "evet: `apt remove` ile kaldırılır"},
    "apt-yetim-plan": {"betik": _apt("plan", _APT_YETIM, APT_YETIM_AZAMI), "duzey": "onaysiz", "izin": "apt-yetim",
                       "aciklama": "apt-yetim ne kaldırırdı, yalnız hesaplar (Debian)", "geri": "gerekmez: hiçbir şey kaldırılmaz"},
    "apt-yetim": {"betik": _apt("yap", _APT_YETIM, APT_YETIM_AZAMI), "duzey": "pin", "plan": "apt-yetim-plan",
                  "komut": "dpkg --remove <aşağıdaki paketler> (ayar dosyaları kalır)",
                  "aciklama": "artık hiçbir paketin gerektirmediği bağımlılıkları kaldırır (Debian); korunan paketler kaldırılmaz, elle kuruldu işaretlenir",
                  "geri": "çoğunlukla: paket hâlâ bir depodaysa yeniden kurulur; elle indirilmiş .deb kurulamayabilir"},
    "pacman-guncelle": {"betik": "exec /usr/bin/pacman -Syu --noconfirm", "duzey": "pin",
                        "aciklama": "BÜTÜN paketleri günceller (Arch)", "geri": "hayır: anlık görüntü yoksa toplu dönüş yok"},
    "dnf-guncelle": {"betik": "exec /usr/bin/dnf -y upgrade", "duzey": "pin",
                     "aciklama": "BÜTÜN paketleri günceller (Fedora)", "geri": "kısmen: dnf history undo"},
    "yeniden-baslat": {"betik": "exec /usr/bin/systemctl reboot", "duzey": "pin", "kopar": True,
                       "aciklama": "cihazı yeniden başlatır", "geri": "hayır: açık işler ve kaydedilmemiş veri gider"},
    "kapat": {"betik": "exec /usr/bin/systemctl poweroff", "duzey": "pin", "kopar": True,
              "aciklama": "cihazı kapatır", "geri": "hayır: uzaktan geri açılamaz"},
}


class AraciHata(Exception):
    """`durum`: çağıranın ayırt edeceği kısa ad. İleti parola içermez."""

    def __init__(self, durum: str, ileti: str):
        super().__init__(ileti)
        self.durum = durum


def arg_denetle(eylem: str, arg: list) -> list[str]:
    if eylem not in UZAK:
        raise AraciHata("eylem", f"katalogda yok: {str(eylem)[:40]!r}")
    if not isinstance(arg, list) or not all(isinstance(a, str) for a in arg):
        raise AraciHata("eylem", "argüman listesi geçersiz")
    if "plan" in UZAK[eylem]:  # onaylanan planın özeti, sonra planın kendi argümanları
        if not arg or not OZET_RE.fullmatch(arg[0]):
            raise AraciHata("eylem", f"{eylem} onaylanan planın özetini ister")
        return [arg[0], *arg_denetle(UZAK[eylem]["plan"], arg[1:])]
    if UZAK[eylem].get("arg") == "paket":
        if not 1 <= len(arg) <= APT_PAKET or not all(APT_PAKET_RE.fullmatch(a) for a in arg):
            raise AraciHata("eylem", f"bir ile {APT_PAKET} arasında tam paket adı gerekir (seçenek, sürüm, yol ya da adres olamaz)")
        return list(dict.fromkeys(arg))
    if UZAK[eylem].get("arg") == "birim":
        if len(arg) != 1 or not BIRIM_RE.fullmatch(arg[0]):
            raise AraciHata("eylem", f"{eylem} tek bir servis adı ister (ör. ornek.service)")
        if any(fnmatch.fnmatchcase(arg[0], k) for k in YASAK_BIRIM):
            raise AraciHata("eylem", f"{arg[0]} cihazı kapatır, uyutur ya da root kabuğu açar; bu işlemle çalıştırılamaz")
    elif arg:
        raise AraciHata("eylem", f"{eylem} argüman almaz")
    return arg


# ---------------------------------------------------------------- mühürlü yük


def yuk_denetle(y: dict) -> dict:
    """Mührün içindeki kayıt. Alanlar `ssh` ayar dosyasına girer: biçim dışı her değer RET."""
    ok = (isinstance(y, dict) and y.get("v") == SURUM and all(isinstance(y.get(k), str) for k in
          ("kimlik", "ad", "kullanici", "adres", "host_anahtari", "parola"))
          and KIMLIK_RE.fullmatch(y["kimlik"]) and AD_RE.fullmatch(y["ad"]) and KULLANICI_RE.fullmatch(y["kullanici"])
          and ADRES_RE.fullmatch(y["adres"]) and HOST_RE.fullmatch(y["host_anahtari"])
          and type(y.get("port")) is int and 0 < y["port"] < 65536)
    if not ok:
        raise AraciHata("kayit", "kayıt alanları geçersiz")
    p = y["parola"]
    if not PAROLA_EN_AZ <= len(p) <= PAROLA_EN_COK or any(ord(c) < 32 or ord(c) == 127 for c in p):
        raise AraciHata("kayit", f"parola {PAROLA_EN_AZ}-{PAROLA_EN_COK} karakter olmalı, denetim karakteri içeremez")
    try:
        p.encode("utf-8")
    except UnicodeEncodeError:  # JSON'daki tek vekil karakter
        raise AraciHata("kayit", "parola geçersiz karakter içeriyor") from None
    c = y.get("cihaz")
    if c is not None and not (isinstance(c, str) and CIHAZ_RE.fullmatch(c)):
        raise AraciHata("kayit", "cihaz kimliği geçersiz")
    e = y.get("eylemler", ())  # alan zorunlu: `None` "hepsi" demektir, eksik alan bozuk kayıttır
    if e is not None and (not isinstance(e, list) or not e or not all(isinstance(x, str) and x in UZAK for x in e)):
        raise AraciHata("kayit", "izinli işlem listesi geçersiz")
    return y


def yuk_paketle(y: dict) -> bytes:
    b = json.dumps(yuk_denetle(y), ensure_ascii=False, sort_keys=True).encode("utf-8")
    return b + b" " * (-len(b) % YUK_BOY)


def yuk_ac(muhur: str, gizli: bytes, amac: bytes = AMAC) -> dict:
    if not isinstance(muhur, str) or len(muhur) > ISTEK_AZAMI:
        raise AraciHata("kayit", "mühür yok")
    try:
        return yuk_denetle(json.loads(ac(b64c(muhur), gizli, amac)))
    except (SifreHata, ValueError):
        raise AraciHata("muhur", "kayıt bu makinenin aracı anahtarıyla açılmadı") from None


# ---------------------------------------------------------------- root dosyaları


def _yol(ad: str) -> str:
    return os.path.join(DIZIN, ad)


def _root_oku(ad: str, gizli: bool) -> bytes:
    fd = os.open(_yol(ad), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(fd)
        if st.st_uid != os.geteuid() or st.st_mode & (0o077 if gizli else 0o022):
            raise AraciHata("kurulum", f"{ad}: sahip ya da izin yanlış")
        b = f.read(ROOT_AZAMI + 1)
        if len(b) > ROOT_AZAMI:  # kırpılmış iptal listesi iptal edilmiş kaydı çalıştırırdı
            raise AraciHata("kurulum", f"{ad}: dosya çok büyük; durduruldu")
        return b


def anahtar_kur() -> None:
    """Kurulum betiği root olarak çağırır; var olan anahtara dokunmaz (kayıtlar açılmaz olurdu)."""
    os.makedirs(DIZIN, mode=0o755, exist_ok=True)
    if not os.path.exists(_yol("muhur.key")):
        g, a = anahtar_cifti()
        for ad, veri, kip in (("muhur.pub", b64(a), 0o644), ("muhur.key", b64(g), 0o600)):
            fd = os.open(_yol(ad), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | O_BINARY, kip)
            with os.fdopen(fd, "w", encoding="ascii", newline="") as f:
                f.write(veri + "\n")
            os.chmod(_yol(ad), kip)
    if not os.path.exists(_yol("ssh_ed25519")):
        subprocess.run([SSH_KEYGEN, "-q", "-t", "ed25519", "-N", "", "-C", "bellek-cihaz-araci", "-f", _yol("ssh_ed25519")],
                       check=True, stdin=subprocess.DEVNULL)
    os.chmod(_yol("ssh_ed25519"), 0o600)
    os.chmod(_yol("ssh_ed25519.pub"), 0o644)


def iptaller() -> set[str]:
    try:
        return set(_root_oku("iptal", False).decode("ascii", "replace").split())
    except FileNotFoundError:
        return set()


def iptal_et(kimlik) -> None:
    """Kalıcıdır: kaydın eski kopyası ve yedekten dönen aynı kayıt da artık çalışmaz. `_kilit` altında çağrılır; bu dosyanın
    kendisi kilitlenmez: herkes okuyabildiği için herhangi bir süreç kilidini tutup iptali bekletebilirdi."""
    if not isinstance(kimlik, str) or not KIMLIK_RE.fullmatch(kimlik):
        raise AraciHata("kayit", "kayıt kimliği geçersiz")
    fd = os.open(_yol("iptal"), os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC | O_BINARY, 0o644)
    with os.fdopen(fd, "r+", encoding="ascii", newline="") as f:
        f.seek(0)
        var = f.read(ROOT_AZAMI + 1)
        if len(var) <= ROOT_AZAMI and kimlik in var.split():
            return
        yeni = ("\n" if var and not var.endswith("\n") else "") + kimlik + "\n"  # yarım kalmış son satıra yapışmasın
        if len(var) + len(yeni) > ROOT_AZAMI:
            raise AraciHata("iptal-dolu", "iptal listesi dolu; bu iptal YAZILMADI. Cihazda parolayı `passwd` ile değiştirin")
        f.write(yeni)
        f.flush()
        os.fsync(fd)


# ---------------------------------------------------------------- geçerli kayıtlar


@contextlib.contextmanager
def _kilit():
    import fcntl  # Windows'ta yok; katalog ve biçim denetimi orada da içe aktarılır
    fd = os.open(_yol("kilit"), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC | O_BINARY, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _yaz(yol: str, metin: str) -> None:
    """0600 ve bütün ya da hiç: elektrik kesilirse eski dosya bozulmaz."""
    fd, gecici = tempfile.mkstemp(dir=os.path.dirname(yol), prefix=".yeni-")
    try:
        with os.fdopen(fd, "w", encoding="ascii", newline="") as f:
            f.write(metin + "\n")
            f.flush()
            os.fsync(fd)
        os.replace(gecici, yol)
    except BaseException:
        os.unlink(gecici)
        raise


def gecerli() -> dict:
    """{cihaz adı: {"kimlik", "cihaz", "ozet", "eylemler"}}: adın çalışabilen tek mührü. Bozuk dosya boş sayılmaz, aracı durur."""
    try:
        v = json.loads(_root_oku("gecerli", True))
    except FileNotFoundError:
        return {}
    except ValueError:
        v = None
    if not isinstance(v, dict) or not all(isinstance(k, dict) and isinstance(k.get("kimlik"), str) for k in v.values()):
        raise AraciHata("kurulum", "gecerli: dosya bozuk; durduruldu")
    return v


def _ozet(muhur: str) -> str:
    """Kaydı mührün kendisine bağlar: mührü açık anahtarla herkes üretir, kimliği üreten seçer. Yalnız kimliğe bakılsaydı bilinen
    kimlikle başka parola taşıyan mühür geçerli sayılır, sınırsız tahmin yolu olurdu."""
    return hashlib.sha256(muhur.strip().encode("ascii", "replace")).hexdigest()


def kaydet(ad, muhur) -> list[str]:
    """Mührü adın geçerli kaydı yapar; adın ve aynı cihazın (adı değişmiş olabilir) önceki mühürlerini kalıcı iptal eder.
    Mühür bu çağrıdan ÖNCE hiçbir yere yazılmaz: her mühür ya buradadır ya iptal listesinde. Dönüş: düşen eski adlar."""
    _kayit_yolu(ad)
    y = yuk_ac(muhur, _gizli())
    if y["ad"] != ad:
        raise AraciHata("kayit", "kayıt başka bir cihazın")
    with _kilit():
        if y["kimlik"] in iptaller():
            raise AraciHata("iptal", "bu kayıt iptal edilmiş")
        g = gecerli()
        onceki = (g.get(ad) or {}).get("cihaz")
        cihaz = y.get("cihaz") or onceki
        if onceki and cihaz != onceki:
            raise AraciHata("cihaz", f"{ad} adıyla kayıtlı parola başka bir cihazın (adı sonradan değişmiş). Önce onu iptal edin: "
                                     f"./bellek cihaz parola-iptal {ad}")
        dusen = [a for a, k in g.items() if a != ad and cihaz and k.get("cihaz") == cihaz]
        if len(set(g) - set(dusen) | {ad}) > KAYIT_AZAMI:
            raise AraciHata("kayit", f"en çok {KAYIT_AZAMI} cihaz saklanır")
        for a in [*dusen, ad]:  # önce iptal: yarıda kesilirse eski mühür ölü, yenisi henüz geçersizdir
            if a in g and g[a]["kimlik"] != y["kimlik"]:
                iptal_et(g[a]["kimlik"])
        yeni = {"kimlik": y["kimlik"], "cihaz": cihaz, "ozet": _ozet(muhur), "eylemler": y["eylemler"]}
        _yaz(_yol("gecerli"), json.dumps({**{a: k for a, k in g.items() if a not in dusen}, ad: yeni}, sort_keys=True))
    return dusen


def iptal(ad, cihaz=None) -> list[str]:
    """Adın (ya da `cihaz` verilirse o cihazın; kimliksiz kayıtta adın) geçerli mührünü kalıcı iptal eder. Kimliği çağırandan
    ALMAZ: kullanıcının listesindeki kimlik değiştirilmiş olabilir. Dönüş: iptal edilen adlar."""
    _kayit_yolu(ad)
    with _kilit():
        g = gecerli()
        adlar = [a for a, k in g.items() if (k["cihaz"] == cihaz if cihaz and k.get("cihaz") else a == ad)]
        for a in adlar:
            iptal_et(g[a]["kimlik"])
        if adlar:
            _yaz(_yol("gecerli"), json.dumps({a: k for a, k in g.items() if a not in adlar}, sort_keys=True))
    return adlar


# ---------------------------------------------------------------- yanlış parola sınırı


def _denemeler() -> dict:
    """{hesap özeti: [[zaman, işaret], …]}. Bozuk dosya boş sayılmaz: sınır sessizce sıfırlanmasın."""
    try:
        v = json.loads(_root_oku("deneme", True))
    except FileNotFoundError:
        return {}
    except ValueError:
        v = None
    if not isinstance(v, dict) or not all(isinstance(k, list) and all(isinstance(x, list) and len(x) == 2 and type(x[0]) is int for x in k)
                                          for k in v.values()):
        raise AraciHata("kurulum", "deneme: dosya bozuk; durduruldu")
    simdi = int(time.time())
    v = {h: [x for x in k if abs(simdi - x[0]) < RED_SN] for h, k in v.items()}
    return {h: k for h, k in v.items() if k}


def _hesap(y: dict) -> str:
    """Cihaz adı ya da adres değil SSH kimliği: aynı cihaza başka adla yeni deneme hakkı açılmaz."""
    return hashlib.sha256(f"{y['kullanici']}\n{y['host_anahtari']}".encode("ascii")).hexdigest()


def deneme_ayir(y: dict) -> str:
    """Parola gönderilmeden ÖNCE bir hak ayırır: eşzamanlı ya da yarıda öldürülen istekler sınırı aşamaz."""
    isaret, h = secrets.token_hex(8), _hesap(y)
    with _kilit():
        v = _denemeler()
        if len(v.get(h, ())) >= RED_AZAMI or (h not in v and len(v) >= SINA_HESAP_AZAMI):
            raise AraciHata("bekle", f"bu hesap için çok fazla yanlış parola denendi ya da sonuçlanmamış denemeler var; {RED_SN // 60} dakika "
                                     "sonra yeniden deneyin")
        v.setdefault(h, []).append([int(time.time()), isaret])
        _yaz(_yol("deneme"), json.dumps(v, sort_keys=True))
    return isaret


def deneme_birak(y: dict, isaret: str) -> None:
    """Parola reddedilmediyse yalnız KENDİ hakkını geri verir. Başarı öteki yanlışları silmez: elinde çalışan bir mühür olan
    ajan her tahminden sonra sayacı sıfırlatabilirdi."""
    with _kilit():
        v, h = _denemeler(), _hesap(y)
        v[h] = [x for x in v.get(h, ()) if x[1] != isaret]
        _yaz(_yol("deneme"), json.dumps({a: k for a, k in v.items() if k}, sort_keys=True))


def sinirli(y: dict, eylem: str, arg: list[str], sure: float) -> dict:
    """Doğruluğu henüz görülmemiş parola: her deneme bir haktır."""
    isaret = deneme_ayir(y)
    r = uzakta(y, eylem, arg, sure)
    # Yalnız parolanın gönderilmediği ya da doğru olduğu bilinen sonuç hakkı geri verir. `koptu` vermez: araya giren bir aktarıcı
    # yanlış parolada bağlantıyı keserek sınırsız deneyebilirdi.
    if r["durum"] in ("tamam", "baglanti", "host-anahtari", "ssh-izin", "sudo-yok", "sudo-yetki"):
        with contextlib.suppress(OSError, AraciHata):  # uzak iş bitti: sayaç yazılamazsa sonuç yine söylenir, hak dolana dek düşmez
            deneme_birak(y, isaret)
    return r


def _denendi(ad: str, ozet: str, oldu: bool) -> None:
    """Cihaz bu mührün parolasını kabul etti: sonraki işlemler sayaca girmez (tahmin değildir). Sonradan reddederse yine girer."""
    with _kilit():
        g = gecerli()
        if (g.get(ad) or {}).get("ozet") == ozet:
            _yaz(_yol("gecerli"), json.dumps({**g, ad: {**g[ad], "denendi": oldu}}, sort_keys=True))


def sina(ad, muhur) -> dict:
    """Mührü KAYDETMEDEN dener (yalnız `dene`): `gecerli`ye yazmaz, önceki kayda dokunmaz."""
    y = yuk_ac(muhur, _gizli())
    if y["ad"] != ad:
        raise AraciHata("kayit", "kayıt başka bir cihazın")
    if y["kimlik"] in iptaller():
        raise AraciHata("iptal", "bu kayıt iptal edilmiş")
    return sinirli(y, "dene", [], SINA_SURE_SN)


# ---------------------------------------------------------------- uzak komut


def ssh_ayari(y: dict, d: str) -> str:
    """Adres argümanda değil bu root dosyasındadır: `ps` çıktısında yalnız takma ad görünür."""
    return "\n".join([
        "Host bellek-cihaz", f"  HostName {y['adres'].replace('%', '%%')}", f"  User {y['kullanici']}", f"  Port {y['port']}",
        "  HostKeyAlias bellek-cihaz", f"  UserKnownHostsFile {d}/kh", "  GlobalKnownHostsFile /dev/null",
        "  StrictHostKeyChecking yes", "  HostKeyAlgorithms ssh-ed25519", "  UpdateHostKeys no",
        f"  IdentityFile {_yol('ssh_ed25519')}", "  IdentitiesOnly yes", "  IdentityAgent none", "  BatchMode yes",
        "  PubkeyAuthentication yes", "  PreferredAuthentications publickey", "  ForwardAgent no", "  ForwardX11 no",
        "  ClearAllForwardings yes", "  PermitLocalCommand no", "  ProxyCommand none", "  ControlMaster no", "  ControlPath none",
        "  RequestTTY no", "  ConnectTimeout 15", "  ServerAliveInterval 15", "  LogLevel ERROR"]) + "\n"


def _tek(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


# ---------------------------------------------------------------- root'a ait kayıt deposu (masaüstü kasası olmayan sistem)


def _kayit_yolu(ad) -> str:
    if not isinstance(ad, str) or not AD_RE.fullmatch(ad):
        raise AraciHata("kayit", "cihaz adı geçersiz")
    return os.path.join(_yol("kayit"), ad + ".muhur")


def _gizli() -> bytes:
    return b64c(_root_oku("muhur.key", True).decode("ascii").strip())


def kayit_oku(ad) -> str:
    _kayit_yolu(ad)
    try:
        return _root_oku(os.path.join("kayit", ad + ".muhur"), True).decode("ascii", "replace").strip()
    except FileNotFoundError:
        raise AraciHata("kayit-yok", "bu cihaz için saklı kayıt yok") from None


def kayit_yaz(ad, muhur) -> None:
    """Yalnız açılabilen, adı tutan ve iptal edilmemiş mühür yazılır. Kayıt dışarı verilmez (`ozet` yalnız sha256 döner)."""
    yol, y = _kayit_yolu(ad), yuk_ac(muhur, _gizli())
    if y["ad"] != ad:
        raise AraciHata("kayit", "kayıt başka bir cihazın")
    if y["kimlik"] in iptaller():
        raise AraciHata("iptal", "bu kayıt iptal edilmiş")
    d = os.path.dirname(yol)
    os.makedirs(d, mode=0o700, exist_ok=True)
    if not os.path.exists(yol) and len(os.listdir(d)) >= KAYIT_AZAMI:
        raise AraciHata("kayit", f"en çok {KAYIT_AZAMI} cihaz saklanır")
    _yaz(yol, muhur)


def kayit_sil(ad) -> None:
    with contextlib.suppress(FileNotFoundError):
        os.unlink(_kayit_yolu(ad))


def uzak_komut(eylem: str, arg: list[str], isaret: str) -> str:
    """Önce `<işaret>-hazir` basılır: parola ancak ondan sonra gönderilir, öncesindeki hata deneme sayılmaz.
    `-k`: hedefte önbellek okunmaz ve bırakılmaz. İşaret komutun gerçekten başladığını gösterir. Parola girdide kaldıysa sudo onu sormamıştır
    (NOPASSWD): `-sorulmadi` basılır; `exec </dev/null` ile de komuta geçmez."""
    ic = ('if IFS= read -r p; then p=; printf "\\n%s-sorulmadi\\n" "$0"; fi; printf "\\n%s\\n" "$0"; exec </dev/null; '
          + UZAK[eylem]["betik"])
    dis = 'printf "\\n%s-hazir\\n" "$0"; exec /usr/bin/env LC_ALL=C /usr/bin/sudo -k -S -- /bin/sh -c "$1" "$0" "$2"'
    return " ".join(["/bin/sh -c", _tek(dis), isaret, _tek(ic), _tek(" ".join(arg))])


def _yuzde(p: bytes) -> bytes:
    """URL yüzde kodlaması (ağ modülü çekirdeğe girmesin diye elle)."""
    return b"".join(bytes([b]) if chr(b) in "_.-~" or bytes([b]).isalnum() else b"%%%02X" % b for b in p)


def _izler(parola: str) -> list[bytes]:
    """Çıktıda aranacak biçimler. Üç base64 kayması da aranır: parola daha uzun bir metnin içinde kodlanmış olabilir."""
    p = parola.encode("utf-8")
    out = {p, p[::-1], p.hex().encode(), p.hex().upper().encode(), _yuzde(p)}
    for k in range(3):
        ham = base64.b64encode(b"\0" * k + p).rstrip(b"=")
        orta = ham[(0, 2, 3)[k]:len(ham) - (1 if (k + len(p)) % 3 else 0)]
        out |= {orta, orta.replace(b"+", b"-").replace(b"/", b"_")}
    return [x for x in out if len(x) >= PAROLA_EN_AZ]


def _akit(fd: int, izler: list[bytes], hazir: bytes, gonder) -> tuple[bytes, bool, bool]:
    """Çıktının son `CIKTI_AZAMI` baytı, parolanın akışın HERHANGİ bir yerinde geçip geçmediği, `gonder`in çağrılıp çağrılmadığı
    (`hazir` işareti görülünce bir kez)."""
    kuyruk, onceki, sizdi, gitti, pay = b"", b"", False, False, max(map(len, [*izler, hazir])) - 1
    while True:
        parca = os.read(fd, 65536)
        if not parca:
            return kuyruk, sizdi, gitti
        pencere = onceki + parca
        if not gitti and hazir in pencere:
            gitti = True
            gonder()
        sizdi = sizdi or any(x in pencere for x in izler)
        onceki = pencere[-pay:]
        kuyruk = (kuyruk + parca)[-CIKTI_AZAMI:]


def uzakta(y: dict, eylem: str, arg: list[str], sure: float = SURE_SN) -> dict:
    isaret = "bellek-" + secrets.token_hex(12)
    with tempfile.TemporaryDirectory(prefix="bellek-araci-", dir="/run" if os.geteuid() == 0 and os.path.isdir("/run") else None) as d:
        for ad, icerik in (("kh", f"bellek-cihaz {y['host_anahtari']}\n"), ("ayar", ssh_ayari(y, d))):
            with open(os.path.join(d, ad), "x", encoding="ascii", newline="") as f:
                f.write(icerik)
        p = subprocess.Popen([SSH, "-T", "-F", os.path.join(d, "ayar"), "bellek-cihaz", uzak_komut(eylem, arg, isaret)],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd="/",
                             env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, start_new_session=True)
        doldu = threading.Event()

        def oldur() -> None:
            doldu.set()
            with contextlib.suppress(ProcessLookupError):
                os.killpg(p.pid, signal.SIGKILL)

        def gonder() -> None:
            with contextlib.suppress(BrokenPipeError):
                p.stdin.write(y["parola"].encode("utf-8") + b"\n")
                p.stdin.flush()
            with contextlib.suppress(BrokenPipeError):
                p.stdin.close()

        t = threading.Timer(sure, oldur)
        t.start()
        try:
            ham, sizdi, gitti = _akit(p.stdout.fileno(), _izler(y["parola"]), f"\n{isaret}-hazir\n".encode(), gonder)
            rc = p.wait()
        finally:
            t.cancel()
            p.stdout.close()
            with contextlib.suppress(BrokenPipeError):
                p.stdin.close()
    return yorumla(eylem, rc, ham, sizdi, isaret, doldu.is_set(), gitti)


def yorumla(eylem: str, rc: int, ham: bytes, sizdi: bool, isaret: str, doldu: bool, gitti: bool) -> dict:
    metin = ham.decode("utf-8", "replace").replace(f"\n{isaret}-hazir\n", "\n")
    basladi = f"\n{isaret}\n" in metin or len(ham) >= CIKTI_AZAMI
    if sizdi:
        return {"durum": "parola-cikti", "rc": rc, "cikti": "", "ileti": "komut çalıştı ama çıktısı parolayı içeriyor; çıktı gösterilmedi"
                if basladi else "bağlantı çıktısı parolayı içeriyor; gösterilmedi"}
    if doldu and not gitti:
        return {"durum": "baglanti", "rc": 124, "cikti": "", "ileti": "cihaz süresinde yanıt vermedi; parola gönderilmedi"}
    if doldu:
        return {"durum": "sure", "rc": 124, "cikti": metin.split(f"\n{isaret}\n")[-1] if basladi else "",
                "ileti": "süre doldu; komut cihazda sürüyor olabilir"}
    if basladi:
        if rc == 255 and UZAK[eylem].get("kopar"):
            rc = 0
        return {"durum": "tamam", "rc": rc, "cikti": metin.split(f"\n{isaret}\n")[-1],
                "ileti": "cihaz bu hesaba sudo parolası sormuyor (NOPASSWD); yazılan parola DOĞRULANMADI" if f"\n{isaret}-sorulmadi\n" in metin else ""}
    on = " ".join(metin.split())[-400:]
    if rc == 127 and "/usr/bin/sudo" in on:
        return {"durum": "sudo-yok", "rc": rc, "cikti": "", "ileti": "cihazda sudo kurulu değil"}
    if re.search(r"is not in the sudoers file|may not run sudo|is not allowed to execute", on, re.I):
        return {"durum": "sudo-yetki", "rc": rc, "cikti": "", "ileti": "hesabın bu cihazda sudo yetkisi yok"}
    if rc == 255 and gitti:
        return {"durum": "koptu", "rc": rc, "cikti": "", "ileti": "parola gönderildikten sonra bağlantı koptu; sonuç bilinmiyor"}
    if rc == 255 and ("HOST IDENTIFICATION HAS CHANGED" in on or "host key" in on.lower()):  # 255: ssh'nin kendi hatası
        return {"durum": "host-anahtari", "rc": rc, "cikti": "", "ileti": "cihazın SSH kimliği kayıttakiyle aynı değil; parola GÖNDERİLMEDİ"}
    if "Permission denied" in on and rc == 255:
        return {"durum": "ssh-izin", "rc": rc, "cikti": "", "ileti": "cihaz aracının SSH anahtarını tanımıyor"}
    if rc == 255:
        return {"durum": "baglanti", "rc": rc, "cikti": "", "ileti": f"cihaza bağlanılamadı: {on}"}
    if re.search(r"incorrect (?:password|authentication)|try again|no password was provided|authentication fail", on, re.I):
        return {"durum": "parola-red", "rc": rc, "cikti": "", "ileti": "cihaz parolayı kabul etmedi"}
    return {"durum": "sudo", "rc": rc, "cikti": "", "ileti": f"komut başlamadı: {on}"}


# ---------------------------------------------------------------- istek


def isle(istek: dict) -> dict:
    if not isinstance(istek, dict) or istek.get("v") != SURUM:
        raise AraciHata("surum", "istek biçimi tanınmadı (aracı ile bellek sürümü farklı olabilir)")
    islem, ad, tamam = istek.get("islem"), istek.get("ad"), {"durum": "tamam", "rc": 0, "cikti": "", "ileti": ""}
    if islem == "iptal":
        return {**tamam, "adlar": iptal(ad, istek.get("cihaz"))}
    if islem == "kaydet":
        return {**tamam, "adlar": kaydet(ad, istek.get("muhur"))}
    if islem == "sina":
        return sina(ad, istek.get("muhur"))
    if islem == "bagli":
        olu = iptaller()  # `kaydet` iptalden sonra yarıda kesildiyse eski kimlik burada kalmış olabilir
        g = {a: k for a, k in gecerli().items() if k["kimlik"] not in olu and k.get("ozet")}
        return {**tamam, "adlar": {a: k.get("cihaz") for a, k in g.items()}, "eylemler": {a: k["eylemler"] for a, k in g.items() if "eylemler" in k}}
    if islem == "sakla":
        kayit_yaz(ad, istek.get("muhur"))
        return tamam
    if islem == "unut":
        kayit_sil(ad)
        return tamam
    if islem == "ozet":
        return {**tamam, "ozet": hashlib.sha256(kayit_oku(ad).encode("ascii", "replace")).hexdigest()}
    if islem != "calistir":
        raise AraciHata("eylem", "bilinmeyen istek")
    eylem = istek.get("eylem")
    arg = arg_denetle(eylem, istek.get("arg") or [])
    muhur = kayit_oku(ad) if istek.get("kayitli") is True else istek.get("muhur")
    y = yuk_ac(muhur, _gizli())
    if y["ad"] != ad:
        raise AraciHata("kayit", "kayıt başka bir cihazın")  # onayda görünen ad ile gidilen cihaz aynı olmalı
    if y["kimlik"] in iptaller():
        raise AraciHata("iptal", "bu kayıt iptal edilmiş")
    kayit, ozet = gecerli().get(ad) or {}, _ozet(muhur)
    if kayit.get("kimlik") != y["kimlik"] or kayit.get("ozet") != ozet:
        raise AraciHata("gecersiz", "bu cihazın geçerli kaydı bu değil; parola yeniden eklenmeli")
    if y["eylemler"] is not None and not {eylem, UZAK[eylem].get("izin")} & set(y["eylemler"]) and eylem != "dene":
        raise AraciHata("eylem", f"{eylem} bu cihaz için izinli değil")
    if kayit.get("denendi") is True:
        r = uzakta(y, eylem, arg)
        if r["durum"] in ("parola-red", "koptu"):  # cihazın parolası değişmiş: aynı mühürle yinelemek hesabı kilitlemesin
            with contextlib.suppress(OSError, AraciHata):
                _denendi(ad, ozet, False)
            with contextlib.suppress(OSError, AraciHata):
                deneme_ayir(y)
        return r
    r = sinirli(y, eylem, arg, SURE_SN)  # `kaydet` + `calistir` de tahmin yolu olmasın
    if r["durum"] == "tamam" and not r["ileti"]:  # ileti: parola hiç sorulmadı
        with contextlib.suppress(OSError):  # işlem yapıldı: işaret yazılamazsa yalnız sonraki işlem yine sayaca girer
            _denendi(ad, ozet, True)
    return r


def main(argv: list[str]) -> int:
    with contextlib.suppress(ImportError, ValueError, OSError):
        import resource
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    if os.geteuid() != 0:
        print("bellek cihaz aracısı: root olarak kurulur ve sudo ile çağrılır", file=sys.stderr)
        return 2
    if argv == ["--kur"]:
        anahtar_kur()
        return 0
    if argv:
        return 2
    try:
        r = isle(json.loads(sys.stdin.buffer.read(ISTEK_AZAMI + 1)[:ISTEK_AZAMI + 1].decode("utf-8")))
    except AraciHata as e:
        r = {"durum": e.durum, "rc": 2, "cikti": "", "ileti": str(e)}
    except (OSError, ValueError) as e:
        r = {"durum": "hata", "rc": 2, "cikti": "", "ileti": f"aracı çalışamadı ({type(e).__name__})"}
    print(json.dumps(r, ensure_ascii=False))
    return 0


# <yalniz-paket>
def metin() -> str:
    """Kurulacak tek dosya: `sifre` + bu modül, paket içi bağ yok. Kullanıcı kurulum betiğinde aynen okur."""
    def al(m) -> str:
        with open(m, encoding="utf-8") as f:
            s = f.read()
        s = re.sub(r"(?ms)^# <yalniz-paket>\n.*?^# </yalniz-paket>\n", "", s)
        return s.replace("from __future__ import annotations\n", "", 1)
    govde = al(sifre.__file__) + "\n\n" + al(__file__)
    return ("#!/usr/bin/python3 -IS\n# bellek cihaz parola aracısı: `bellek yetki kur` üretti, elle düzenlemeyin.\n"
            "from __future__ import annotations\n" + govde + '\n\nif __name__ == "__main__":\n    sys.exit(main(sys.argv[1:]))\n')
# </yalniz-paket>
