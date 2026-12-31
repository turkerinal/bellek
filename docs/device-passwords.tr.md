# Öteki cihazların parolası

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

Kendi cihazlarınızda yönetici işi yaparken parolayı her seferinde yazmayın diye. Parola KWallet'ta ya da Secret Service'te **mühürlü** durur;
masaüstü olmayan sistemde yalnız root'un okuduğu bir dosyada ([aşağıda](#masaüstü-olmayan-sistem-debian-minimal)). Mührü yalnız root'a ait küçük bir aracı açar; ajan parolayı kullanır ama göremez. Yalnız Linux'ta çalışır ve siz kurmadıkça kapalıdır.

Saklanan, öteki cihazdaki hesabın `sudo` parolasıdır. Bu cihazın `sudo` parolası saklanmaz. SSH girişi parolayla değil, aracının kendi anahtarıyla
yapılır; giriş parolanız da saklanmaz.

## Kurulum (bir kez)

```bash
bellek yetki durum                     # zaten etkin eylemler
bellek yetki kur cihaz-araci           # etkin eylemleriniz varsa adlarını da yazın: liste baştan yazılır
sudo sh ~/.config/bellek/yetki-kur.sh  # SİZ, okuduktan sonra
```

## Masaüstü olmayan sistem (Debian minimal)

KWallet ya da Secret Service yoksa ek paket gerekmez. Kayıt mühürlü olarak `/etc/bellek-cihaz-araci/kayit/` altında durur; klasörü yalnız root
okur, ajan mührü bile göremez. Eklerken size sorulur. Farkı şudur: kayıt oturum parolanızla kilitli değildir. Disk şifreli değilse diski ele
geçiren biri parolayı açabilir.

**bellek bu sistemde çalışacaksa** `openssh-client` ve `sudo` gerekir. Root olarak (`su -`):

```bash
apt install openssh-client sudo
```

Hesabınızın sudo yetkisi yoksa kurulum betiğini `su - -c 'sh ~<hesap>/.config/bellek/yetki-kur.sh'` ile çalıştırın. bellek root olarak
çalışıyorsa kurulmaz: root'a karşı bu sınır işlemez.

**Parolası saklanacak cihaz buysa** onun için ayrı bir hesap açın. Debian kurulurken root parolası verildiyse `sudo` kurulu değildir. Root olarak:

```bash
apt install sudo openssh-server
adduser yonetim
adduser yonetim sudo
```

Sonra ana cihazınızda `--hedef yonetim@adres` ile ekleyin. Ajanın SSH anahtarını bu hesaba koymayın.

**Cihaz bellek'le eşleşmişse** (`bellek cihaz kur`) iki şeye dikkat edin:

- Ajan, bellek'in kurulu olduğu hesaba girebilir. O hesabın parolasını saklamayın, yukarıdaki ayrı hesabı kullanın.
- O cihaza `cihaz-araci` ya da başka bir root yetkisi kurarsanız eşleştirmeyle gelen Telegram onayı kapanır (RESIDUAL-RISK OC-14).
  `yetki kur` bunu söyler. Açık kalması için ana cihazda `bellek uzak-onay uydu-anahtar` çalıştırın, yazdığı komutu o cihazda bir kez verin.

## Ekleme, silme, iptal

Hepsi sizin terminalinizde. Parolayı sohbete yazmayın; ajan oturumunda ekleme zaten çalışmaz.

```bash
bellek cihaz parola                                             # numaralı menü: cihaz seç, ekle, yenile ya da iptal et
```

Parola önce denenir: bağlantı, parola ve yönetici yetkisi. Deneme geçerse "1) Kaydet 2) Vazgeç" sorulur; 1 demedikçe hiçbir şey saklanmaz ve
önceki kayıt geçerli kalır. Aracının SSH anahtarı cihazda yoksa eklemeyi önerir ve aynı parolayı kullanır; vazgeçerseniz o anahtar cihazda kalır,
nasıl sileceğiniz yazılır. Yanlış parola hesap başına 15 dakikada en çok iki kez denenir; bunu root aracısı sayar.
Parola gönderildikten sonra kopan bağlantı da sayılır; aracının SSH anahtarı eklenirken yapılan SSH girişi sayılmaz. Hesap `sudo` parolası
istemiyorsa (NOPASSWD) yazdığınızın doğrulanmadığı söylenir.

Aynı işler komutla:

```bash
bellek cihaz parola-ekle laptop --hedef kullanici@laptop.local  # parolayı görünmez sorar, dener, Kaydet'i sorar
bellek cihaz parola-ekle laptop                                 # parola değiştiyse yenile: hesabı yeniden yazarsınız, eski kayıt iptal olur
bellek cihaz parola-ekle nas --hedef kullanici@nas.local --port 2222 --islem gunluk-hata --islem apt-temizle
bellek cihaz parola-durum                                       # cihazlar, kasa, aracı ve işlem listesi
bellek cihaz parola-sil laptop                                  # kaydı ve güncel yedeğini kaldırır
bellek cihaz parola-iptal laptop                                # ayrıca eski kopyaları da kalıcı geçersiz kılar
```

`--islem` izinli işlemleri daraltır ve bunu root aracısı zorlar. Yenilemede daraltma korunur; genişletmek için `--islem hepsi` yazın. Kapı 22
değilse yenilerken de `--port` yazın. Parolayı yazmadan önce ekrandaki hesabı, SSH kimliğini, izinli işlemleri ve yedek durumunu okuyun.

Her cihazın tek geçerli kaydı vardır ve hangisi olduğunu root aracısı tutar. Yenileme ve `parola-iptal` bu kaydı iptal eder; yerel listedeki
bilgi değiştirilmiş ya da silinmiş olsa da kopyalanmış eski mühür çalışmaz. `parola-sil` kopyaları iptal etmez.
Aracıda o adla geçerli kayıt yoksa `parola-iptal` bunu söyler, geçerli adları yazar ve hata koduyla çıkar. `parola-durum` listede olmayıp aracıda
geçerli kalan kayıtları da gösterir. İptalden sonra aracıda hâlâ geçerli olan adlar da yazılır: cihazın parolası başka adla da
kayıtlıysa onu ayrıca iptal edin.

`bellek cihaz cikar` ve `bellek cihaz kur … --geri-al` çıkarılan cihazın parolasını, adı sonradan değişmiş olsa da kendiliğinden iptal eder.
`--json` çıktısındaki `parola` alanı iptal edilenleri (`iptal`), o cihazın olabilecek kayıtları (`supheli`) ve yapılamayanı (`eksik`) verir.
Listede kaydı olmayan ad için `parola-sil` bütün anahtar kasalarını temizler; kurulu ama ulaşılamayan kasa (masaüstü oturumu yok) hatadır.
İptal yazılamazsa komut
"TAMAMLANMADI" der ve 1 ile çıkar; o zaman parolayı geçerli sayın ve komutu yineleyin. Bu yalnız komutu çalıştırdığınız bilgisayardaki kaydı
kapsar: parolayı başka bilgisayarda da sakladıysanız orada `parola-iptal` çalıştırın. Cihazı eşleştirmeden önce eklediyseniz ve sonra adı
değiştiyse kayıt cihaza bağlı değildir; `cihaz cikar` böyle kayıtların adını yazar, eski adıyla `parola-iptal` çalıştırın.

Cihazın adı değiştiyse eski ya da yeni adıyla yenileyebilirsiniz; yeni adla eklemek eski addaki parolayı iptal eder. Eski adı başka bir cihaz
aldıysa ekleme durur ve önce `parola-iptal` ister.
Parolanın sızdığını düşünüyorsanız iptal yetmez: cihazda `passwd` ile değiştirin.

## Telegram'dan ekleme

[telegram-yonlendirici](https://github.com/turkerinal/bellek-extra) kullanıyorsanız `/cihaz sifre` yazın. Cihazı düğmeyle seçersiniz, bot hesabı ve
SSH kimliğini gösterir, parolayı düz ileti olarak yazarsınız. Bot iletiyi okuyunca siler, parolayı dener ve Kaydet düğmesini gösterir.

- Aracının SSH anahtarı cihazda yoksa ayrıca sorulmadan, gerekirse bu parolayla eklenir. Kaydetmeseniz de cihazda kalır.
- **Parola Telegram'dan geçer.** Silinen ileti Telegram sunucusunda, telefon bildiriminde ya da başka bir istemcide kalmış olabilir. Bunu
  istemiyorsanız terminaldeki menüyü kullanın.
- Yeni kayıt yalnız okuyan işlemlere (`dene`, `gunluk-hata`) izinlidir; genişletmek için terminal menüsünü kullanın. Yenilemede kapsam değişmez.
- Hesap yerel kayıttan gösterilir; siz yazmazsınız. Parolayı yazmadan önce adrese ve SSH kimliğine bakın. Kimlik kayıttakinden farklıysa parola istenmez.
- Bu yoldan eklenen parola yedeğe girmez.

## Kullanım

```bash
bellek yetki calistir gunluk-hata --cihaz laptop --neden "…"                         # yalnız okur, sorulmaz
bellek yetki calistir servis-yeniden-baslat ornek.service --cihaz laptop --neden "…" # tek dokunuş
bellek yetki calistir apt-kur jq tree --cihaz laptop --neden "…"                     # resmi depodan kurar, tek dokunuş
bellek yetki calistir apt-yetim --cihaz laptop --neden "…"                           # yetim paketler: her zaman onay
bellek yetki calistir apt-guncelle --cihaz laptop --neden "…"                        # geniş: her zaman onay
```

| İşlem | Onay |
|---|---|
| `dene`, `gunluk-hata`, `apt-kur-plan`, `apt-yetim-plan` | sorulmaz: değişiklik yapmaz |
| `servis-yeniden-baslat`, `apt-temizle`, `pacman-temizle`, `apt-kur` | tek dokunuş (otonom mod açıksa sorulmaz) |
| `apt-yetim`, `apt-guncelle`, `pacman-guncelle`, `dnf-guncelle`, `yeniden-baslat`, `kapat` | her zaman, otonom modda da |

Liste sabittir; serbest komut yoktur. `servis-yeniden-baslat` yalnız çalışan ya da hata vermiş servisi, asıl adıyla kabul eder; cihazı kapatan,
uyutan, root kabuğu açan ya da toplu güncelleme yapan servisleri (`systemd-poweroff`, `debug-shell`, `apt-daily-upgrade` gibi) ve hata vermiş
tek seferlik işleri (`oneshot`) reddeder. Cihaz parolayı reddederse bir daha denenmez, siz yenileyene kadar durur (hesap kilitlenmesin).

`apt-kur` ve `apt-yetim` yalnız Debian 12 ve 13'te çalışır. Önce plan çıkarılır, onayda paketler tek tek görünür; plan onaydan sonra değişirse
hiçbir şey yapılmaz.

- `apt-kur` cihazın kendi depo listesine bakmaz: yalnız `deb.debian.org`, Debian'ın arşiv anahtarıyla. Tek seferde en çok 10 ad ve toplam 250 paket;
  kaldırma ya da yükseltme gerektiren plan reddedilir. Debian, kurulan paketin servisini kendiliğinden başlatabilir.
- `apt-yetim` ayar dosyalarını bırakır. AppImage'ların, elle kurulmuş programların, servislerin ya da cron işlerinin kullandığı paket bulunursa hiçbir şey kaldırmaz; bir dosya
  okunamazsa da durur. Sizin elle çalıştırdığınız komutları ve AppImage'ın sıkıştırılmış içini göremez: listeyi onaylarken okuyun.
  `fuse`, `sudo`, `openssh-server` gibi korunan paketler kaldırılmaz, "elle kuruldu" işaretlenir.

## İsteğe bağlı şifreli yedek

```bash
bellek cihaz parola-yedek ac     # kurtarma anahtarını BİR KEZ gösterir: kâğıda ya da parola yöneticisine yazın
bellek cihaz parola-yedek        # neler yedekte
bellek cihaz parola-geri         # yeni bilgisayarda: anahtarı sorar, kayıtları geri kurar
bellek cihaz parola-yedek kapat  # yedek dosyalarını kasadan kaldırır
```

Yedek, parolayı yazdığınız anda alınır ve yalnız özel kasanıza (`parola-yedek/`) gider. Kasanın uzağı herkese açıksa ya da gizli olduğu
doğrulanamazsa yazılmaz. `parola-geri` var olan kaydın üstüne yalnız adını yazarsanız yazar; aynı cihazın başka adla geçerli parolası varsa eski
yedeği geri koymaz. `parola-geri` aracının SSH anahtarını cihaza eklemeyi önerirse hesabı siz yazarsınız; kapı ve SSH kimliği yedeğin
mühürlü bölümünden gösterilir. Çözen anahtar hiçbir dosyaya, kasaya ya da depoya yazılmaz; kaybederseniz yedek açılamaz.

## Tehdit modeli

| Tehdit | Durum |
|---|---|
| Ajan anahtar kasasını doğrudan okur | **Engellenir:** eline mühür geçer, açan anahtar root'a aittir |
| Ajan süreç listesine, ortama, günlüğe, hafızaya bakar | **Engellenir:** parola yalnız `ssh`in standart girdisindedir |
| Ajan parolayı kendi sunucusuna göndertir | **Engellenir:** hedef ve SSH kimliği mührün içindedir; kimlik değişmişse parola gönderilmez |
| Ajan başka komut ya da başka cihaz ister | **Engellenir:** katalog root'a ait dosyadadır; mühür cihazın adına bağlıdır |
| Komut çıktısı parolayı basar | **Engellenir:** bilinen kodlamalarla aranır, bulunursa çıktı gösterilmez |
| Kasa deposu sızar | **Korunur:** yedek kurtarma anahtarı olmadan açılmaz |
| Bilgisayarın diski çalınır | Anahtar kasası kilidi ve disk şifrelemesi kadar korunur; masaüstü olmayan sistemde yalnız disk şifrelemesi korur |
| Ajan onay sormadan iş yaptırır | **Yavaşlatılır:** kanca reddeder, aracı zorlamaz (aşağıda 2) |

### Kalan riskler

1. **Hedef hesap ele geçmişse parola yakalanır.** O hesaba girebilen biri kabuk başlangıç dosyasına bir satır koyup girdiyi okuyabilir. Ajanın o
   hesaba SSH anahtarı varsa buna ajan da dahildir. En sağlam yol: cihazda yalnız bu iş için ayrı bir `sudo` hesabı açın ve ajanın anahtarını oraya koymayın.
2. **Onayı bellek sorar, aracı zorlamaz.** Kancayı bilerek aşan bir ajan, kataloğundaki bir işi (ör. yeniden başlatma) sormadan yaptırabilir.
   Parolayı yine göremez. İstemediğiniz işleri `--islem` ile dışarıda bırakın: onları root aracısı reddeder.
3. **Parolayı yazmadan önce bozulmuş bir ortam** (değiştirilmiş motor, terminal, tuş kaydedici) parolayı yakalar. Yazmadan önce ekrandaki adrese bakın.
4. Git geçmişindeki eski şifreli yedekler kurtarma anahtarıyla hep açılır. Anahtar sızarsa cihaz parolalarını değiştirin.
5. "Çıktı parolayı içeriyor" iletisi, tahmin deneyen birine çalıştırma başına bir bit bilgi verir. Uzun parola kullanın.
6. **Kayıt listesini aynı kullanıcının her süreci değiştirebilir.** Bu yüzden hedef yenilemede oradan alınmaz, siz yazarsınız; "yerel kayıttakiyle
   aynı" sözü tek başına kanıt değildir. İptal de listeye dayanmaz. Aynı süreç kaydı silebilir, bozabilir, iptal ettirebilir ve reddedilmiş parolayı aracıya yeniden denetebilir (hesap kilitlenebilir).
7. Bir servisi yeniden başlatmak o servise bağlı oturumları koparabilir (ör. ağ ya da masaüstü servisi). Kendi yazdığınız, başka adla güncelleme ya
   da kapatma yapan ve o an çalışan bir servis tanınmaz.
8. Aracı `ssh`i root olarak çalıştırır; şifreleme bilinen yapı taşlarından kuruludur ama bağımsız denetimden geçmemiştir.
9. **Yedek dosyasını kasaya yazabilen biri sahte yedek koyabilir.** Gerçek parolayı açamaz, ama `parola-geri` size onun sunucusunu gösterebilir.
   Hesabı ezbere yazın, SSH kimliğini cihazdakiyle karşılaştırın.

10. **Telegram'dan girilen parola Telegram'dan ve bot sürecinden de geçer.** Telegram hesabınıza, bot anahtarına ya da botun belleğine erişen biri
    parolayı görebilir. Aynı kullanıcının süreci yerel listeyi değiştirip botun başka bir adres göstermesini de sağlayabilir.

Tam liste: [RESIDUAL-RISK.md](RESIDUAL-RISK.md) DP-1…DP-15. Gerekçe: DECISIONS S-210, S-212, S-213, S-214, S-215.

**Daha güvenli seçenek:** öteki cihazda da bellek kuruluysa orada `bellek yetki` kurun ve işi `bellek is` ile verin; o zaman hiç parola saklanmaz.

### Kendi bilgisayarınızda kısa deneme

Gerçek parolayla başlamadan önce cihazda geçici bir hesap ve uydurma bir parola ile deneyin: ekleyin, `dene` ve `gunluk-hata` çalıştırın, iptal edin,
sonra hesabı silin. Anahtar kasasında mühür göründüğüne bakmak için: `secret-tool lookup uygulama bellek-cihaz-parola cihaz laptop`. Masaüstü
olmayan sistemde: `sudo ls /etc/bellek-cihaz-araci/kayit`.
