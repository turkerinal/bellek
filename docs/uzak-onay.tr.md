# Onay düzeyleri, PIN ve Telegram'dan onay (S-139, S-144)

> [README](../README.tr.md)'ye dön. English: [uzak-onay.md](uzak-onay.md).

Ajanın yaptığı her iş üç düzeyden birine düşer. Tablo tek yerdedir (`bellek/duzey.py`) ve OpenCode'da, Claude Code'da,
agy'de ve Telegram'da aynıdır.

| Düzey | Kapsamı |
|---|---|
| Onaysız | okuma, proje içi düzenleme, test, yerel commit ve dal işleri, hafıza yazma, vault senkronu, kendi GitHub hesabının deposuna olağan `git push`, kendi depolarınızda geri alınabilir `gh` işleri (PR, konu, etiket, yeniden çalıştırma), geçici, test, yeniden üretilebilir ya da git'in geri getirebildiği dosyaları, komutun çalıştığı proje klasörünün içindekileri ve proje klasörünün `tmp/` altını silmek |
| Tek dokunuş | geri alınabilir ama geniş etkili: başkasının deposuna gönderim ya da `gh` ile yazma, `gh release create/upload/edit`, `gh repo fork/rename/archive`, `gh workflow …`, gizli depo açan `gh repo create`, vault'ta izin ve kanca dosyalarına dokunmayan git işlemleri, `commit --onayla`, öneri kararları, cihaz ve otomatik senkron ayarı, resmi depodan paket. **Yeni kasalarda sorulmadan yapılır** (bkz. [otonom mod](#otonom-mod-hiç-sormadan-s-150)) |
| PIN | root komutu (`bellek iste` ile çalıştırılmaz: root olarak yalnız isteğe bağlı `bellek yetki` kataloğu çalışır, bkz. [sudo.tr.md](sudo.tr.md)), geri alınamaz silme (proje dışındaki tek dosya, hedefi belirsiz silme, SSH ile silme, `DROP TABLE`), paket yayımlama (`npm publish`, `twine upload`), uzaktaki geçmişi yeniden yazan ya da silen gönderim, depo silmek ya da görünürlüğünü değiştirmek, sırrı ya da vault içeriğini dışarı göndermek, ödeme, onay sisteminin kendisini gevşetmek (`policy.json`, ajan kancaları, `is izin`, `cihaz yonetici-ol`, `cihaz ozel ac`) |

Root komutu ajanın değiştirebileceği kodu çalıştıramaz: sizin kullanıcınızın yazabildiği betik, program, Makefile ya da
çalışma klasörü reddedilir; böyle bir komut, kendiniz çalıştırmanız için size verilir.

Kararsız iş tek dokunuşa, geri alınamıyorsa PIN'e girer.

## Ajan nasıl sorar: `bellek iste`

Kabuk kapısı onaysız komutu geçirir. Üstündeki her şeyde doğrudan çağrıyı reddeder ve ajana sormasını söyler:

```
./bellek iste --neden "<neden>" -- <komut>
```

bellek komutu kendisi sınıflandırır ve açık olan her kanaldan sorar: sohbete sizin yazdığınız onay kodu (her ajan CLI'ı), terminaliniz ve Telegram. İlk
gelen yanıt kazanır, ötekiler kapanır. Onaydan sonra komut bir kez çalışır. Çalışan şey gördüğünüz şeydir: gönderim
gösterilen commit'lere, `gh` gösterilen depoya (`GH_REPO` verilmiş olsa da) sabitlenir, komutta adı geçen dosyaların
özeti alınır ve yanıttan sonra hepsi yeniden hazırlanıp karşılaştırılır. Arada bir şey değiştiyse çalışmaz. `gh auth`,
`codespace`, `alias`, `config` ve `extension` hiç sorulmaz; gönderim önce gizli bilgi taramasından geçer; vault bu yoldan
gönderilmez.

Seçtiğiniz depoların sürümlerini ajan sormadan yayımlasın isterseniz depoları `policy.json`a siz eklersiniz:
`"onaysiz_yayin": ["sahip/depo"]`. Yalnız `gh release create`, `upload` ve `edit`i kapsar.

## Otonom mod: hiç sormadan (S-150)

Uzak sunucuda SSH ile, ajan CLI'nin kendi uzak kipinden, Telegram'dan ya da kendi yazdığınız ajanla çalışırken
Onayla'ya basacak kimse yoksa otonom modu açın. Açıkken onay gereken işler pencereye, terminale ya da Telegram'a
sorulmaz; hemen yapılır.

```
./bellek otonom ac          # tek dokunuşluk işler sormadan
./bellek otonom durum       # mod ve son 10 sormadan onay
./bellek otonom kapat       # eski hâline döner (onaysız)
```

Yeni kasalar tek dokunuşluk işler sorulmadan başlar (S-158); var olan kasanın ayarı değişmez. Kurulumda:
`bin/bellek setup ... --otonom kapali` (her onay sorulur). Ayar `policy.json`dadır (`"otonom": "dugme"`) ve kasayla
birlikte gider: senkronla bağlı her cihazda geçerli olur. PIN düzeyindeki (çok tehlikeli ya da geri alınamaz) işler her
zaman sorulur: eski `pin` düzeyi 0.108.0'da kaldırıldı (S-166); eski `"pin"` değeri `dugme` sayılır.

- Kendi terminalinizden (SSH dahil) `otonom ac` hemen açar. Ajan açmak isterse bir kez sorulur; kanal yoksa açılmaz.
- Tek dokunuşluk işler kapıdan doğrudan geçer, `bellek iste` adımı yoktur (S-161, `otonom_gecis` sayacı). PIN
  düzeyindeki işler yine sorulur: sohbette ya da terminalde sizin yazdığınız rastgele 4 haneli kod, Telegram'da 4 haneli kod.
- Her sormadan onay o günün `log/counters-YYYY-MM-DD.jsonl` dosyasına (`otonom_onay`) yazılır.
- Değişmeyenler: hiçbir onayla yapılmayan işler (örneğin vault'u `git push` ile göndermek), root komutları (root
  olarak yalnız `bellek yetki` kataloğu çalışır), `uzak-onay` kurulumunun kullanıcı terminali istemesi.
- `--pin` seçeneği 0.108.0'da kaldırıldı; yazılırsa bir iletiyle yok sayılır. Otonom mod, `policy.json` ya da ajan
  kancalarını değiştirmek gibi PIN düzeyindeki işleri hiçbir zaman kapsamaz.

## Telegram'da PIN düzeyindeki işler: rastgele 4 haneli kod (S-146)

PIN gerekmez. PIN düzeyindeki bir iş Telegram'dan sorulunca ✅ Onayla'ya basarsınız ve bellek **aynı sohbete rastgele 4
haneli bir kod** gönderir. Aynı dört rakamı sohbete yazarsınız ya da kodun altındaki tuş takımından girip ✅ Tamam'a
basarsınız. Yönlendirici yazdığınız rakamları siler; asistana ve günlüğe hiç iletmez.

- Kod yalnız o istek ve o sohbet için, kriptografik rastgele üretilir. Bir kez geçer, en çok 5 dakika yaşar; süre dolunca
  istek iptal olur.
- 3 yanlış kod (yazı ve tuş takımı birlikte sayılır) isteği iptal eder. Onayla'ya yeniden basmak kodu da hakkı da
  yenilemez. 15 dakikada beş yanlış anahtar ya da kod kanalı 15 dakika kilitler. Karşılaştırma sabit zamanlıdır.
- Kodu bellek kendisi, yalnız izinli sohbete gönderir; isteği açan ajana asla: çıktısına, istek dosyasına, soket yanıtına,
  denetime ve hiçbir bellek kaydına girmez. İstek kapanınca kod mesajı düzenlenir, kod sohbette kalmaz.
- Telegram'a ulaşılamazsa onay çıkmaz: sohbete yazılan onay kodu ya da terminal de yoksa ajan açık hata alır, siz bilgisayardan
  onaylarsınız. Düğme PIN düzeyindeki işi tek başına asla onaylamaz.

Sohbette ve terminalde PIN düzeyindeki iş, uyarıyla birlikte rastgele 4 haneli kod yazılarak onaylanır. Sabit PIN ve root yardımcısı
0.105.0'da kaldırıldı (S-161); `bellek iste` artık root komutu çalıştırmaz. Eski yardımcı kurulu kaldıysa `./bellek doctor`
silinecek dosyaları söyler.

## Telegram onayını açmak

Varsayılan kapalıdır. Yalnız kendi terminalinizde: `./bellek uzak-onay kur --sohbet <sohbet kimliği>`,
`./bellek uzak-onay durum`, `./bellek uzak-onay kapat` (`--sohbet` verilmezse `kur` bilinen sohbetleri listeler);
`./bellek uzak-onay bekleyenler` yanıt bekleyen istekleri gösterir. telegram-yonlendirici tek dokunuşluk işler için 0.8.0 ya da
sonrası, PIN düzeyindeki işler için 0.10.0 ya da sonrası gerekir (eski yönlendirici bu motorla eşlenmemeli). Ayar root'a ait `/etc/bellek-uzak-onay.json` dosyasındadır (S-141); ortam
değişkeni yerini değiştiremez. İsteğe bağlı `--omur 60…1800` istek ömrünü saniye olarak ayarlar.

İstekler tek kullanımlıktır, süresi dolar (varsayılan 10 dakika), içeriğinin SHA-256 özetine bağlıdır ve yalnız izinli
sohbetten yanıt alır. Üç yanlış kod isteği yakar. 15 dakikada beş yanlış anahtar kanalı 15 dakika kilitler. Onay metni
kesilmez: uzunsa birden çok mesaja bölünür, 14.000 karakteri aşarsa uzaktan sorulmaz. Her olay denetime
(`~/.local/state/bellek/uzak-onay/denetim.jsonl` ve `uzak_onay` sayacı) yazılır; hiçbir istek kendiliğinden onaylanmaz.

## İkinci cihazın (uydu) onayını Telegram'dan vermek (S-197)

Bot ana cihazda çalışırken başka bir cihazda (ör. ev sunucusu) bekleyen onay da aynı sohbetten verilebilir. Bot belirteci
uyduya **kopyalanmaz**. Uyduda terminal sorusu aynen sürer; ilk gelen yanıt geçer, öteki kapanır.

1. Ana cihazda (ajan da isteyebilir; PIN düzeyinde size sorulur):
   `./bellek uzak-onay uydu-ekle --cihaz <ad> --ssh <kullanıcı@adres> --kimlik <SSH anahtar dosyası> --bellek-yolu <uydudaki kasa>/bellek`.
   Yalnız bu iş için bir imza anahtarı üretir ve açık yarısını yazar (`./bellek uzak-onay uydu-anahtar` yeniden gösterir).
2. Uyduda **bir kez, sizin elinizle**, etkileşimli terminalde (telefondaki bir SSH uygulaması olur):
   `./bellek uzak-onay uydu-kur --onaylayan '<açık anahtar>'`. Ayar root'a ait dosyaya yazıldığı için `sudo` parolanızı
   sorar. Parolayı Telegram'a yazmayın. Ekrandaki parmak izi ana cihazınkiyle aynı olmalıdır.
3. Ana cihazda aracı çalışmalıdır: `./bellek uzak-onay uydu-role`. Kullanıcı servisi örneği
   (`~/.config/systemd/user/bellek-uydu-role.service`):

```ini
[Service]
ExecStart=%h/bellek-vault/bellek uzak-onay uydu-role
Restart=on-failure
RestartSec=30
[Install]
WantedBy=default.target
```

Aracı uyduya SSH ile kendisi bağlanır (`uydu-dinle`); uydunun ana cihaza erişimi yoktur. Mesajda cihazın adı, komutun
tamamı ve klasör görünür. PIN düzeyinde kod yine istenir. Karar imzalanır; imza cihaz kimliğini, istek kimliğini, içeriğin
özetini (komut, klasör, düzey ve bitiş dahil) ve kararı kapsar. Uydu imzayı kendi belleğindeki istekle doğrular: başka
cihazın, değiştirilmiş, süresi geçmiş ya da ikinci kez gelen karar geçmez. Mesaj ancak uydu kararı kabul edince
"Onaylandı" olur; terminal önce yanıtlandıysa ya da bağlantı koptuysa bu size yazılır. Bir uydunun aynı anda en çok 3 açık
sorusu olur. Çıkarmak: ana cihazda `./bellek uzak-onay uydu-cikar --cihaz <ad>`, uyduda `./bellek uzak-onay kapat`.

**SSH olmadan (cihazlar farklı ağlardaysa):** iki cihaz [kasa kutusuyla](kutu.tr.md) eşleşmişse 1. adımda
`--ssh kasa` yazın, `--kimlik` vermeyin. İstek ve imzalı karar GitHub'daki özel kasa üzerinden gider; imza ve uydudaki
doğrulama aynıdır, yalnız yol değişir. Bir mesajın ulaşması saniyeler sürer. Sır içerdiği anlaşılan istek depoya yazılmaz;
yalnız uydunun kendi ekranından yanıtlanır.

## Neyi korumaz

- **Uydu onayında ana cihaza güvenilir.** Ana cihazda sizin kullanıcınızla keyfi kod çalıştıran bir süreç imza anahtarını
  okuyup onay üretebilir. Kapı anahtarın doğrudan kullanımını reddeder, dolaylı yazımı yakalamayabilir. Aynı süreç SSH
  anahtarıyla uyduda zaten komut çalıştırabilir; uydunun root'una bu yoldan ulaşamaz.

- Tek dokunuş, onay kanalına erişimi kanıtlar; bildiğiniz bir sırrı değil. Sizin kullanıcınızla keyfi kod çalıştırabilen
  bir süreç bot belirtecini okuyup düğme basımı için yönlendiriciyle yarışabilir ya da CLI'ın geçmiş kaydına sahte kullanıcı mesajı yazabilir.
  Tek dokunuş bu yüzden yalnız geri alınabilir işler içindir.
- **Kod, bildiğiniz bir sırrı değil, Telegram sohbetine erişimi kanıtlar.** Kod yanıtladığınız sohbete gelir. Sizin
  kullanıcınızla çalışan, bot belirtecini okuyup `getUpdates` için yönlendiriciyle yarışan bir süreç düğme basışını ve
  sonra yazdığınız rakamları görür, önce davranıp gönderebilir. Bununla yalnız sizin yanıtladığınız isteğin kendisini
  onaylatabilir (anahtar, kod, sohbet ve özet o isteğe bağlıdır); başka bir isteği onaylatamaz, siz harekete geçmeden
  kodu öğrenemez (botun kendi mesajları `getUpdates` ile gelmez) ve kaba kuvvet deneyemez: denemek için bile anahtar
  gerekir ve 3 hak vardır. Kilidi açık Telegram'ınızı ele geçiren onaylayabilir. Yalnız beklediğiniz isteği yanıtlayın,
  önce mesajdaki komutu okuyun.
- Onayladığınız betik dosyasının içeriği mesajda görünmez; adı ve özeti görünür, özet sabitlenir.
- Bot belirtecini bilen bir ajan yanlış anahtar göndererek hakları yakabilir ya da kanalı 15 dakika kilitleyebilir: bu
  hizmet engellemedir, onay değil.
- Ortak birincil grup kullanan çok kullanıcılı makinede o gruptakiler ayar dosyasını (belirteç dahil) okuyabilir.
- Kiralık uzak PC'nin sahibi (root) her şeyi görebilir; bu kanal ona karşı koruma sağlamaz.

## Protokol v2 (motor ↔ yönlendirici)

Kuyruk: hesabın ev dizininde `~/.local/state/bellek/uzak-onay/` (0700; ortam değişkeniyle taşınamaz). İstek dosyası
`istek-<id>.json`: `surum, id, baslik, metin, baglam, cihaz, seviye, olusturma, bitis, bitis_ts, ozet_sha256, soket`; sır
içermez. `seviye` `dugme` ya da `kod`dur (0.94.0; 0.93'teki `pin` tuş takımı kalktı). Soket dinlemeye başladıktan sonra yazılır, karar
ya da süre sonunda silinir. Motor mesajı Bot API ile kendisi gönderir (`protect_content` açık; `getUpdates` çağırmaz).
Düğmelerin `callback_data`sı `uo2|<id>|e|<anahtar>` ve `uo2|<id>|h|<anahtar>` biçimindedir (anahtar 22 karakter,
`[A-Za-z0-9_-]`); kod mesajının tuş takımının tuşları da `e` düğmesidir ve yönlendirici onları sırayla ve eksiksiz iletir. Yönlendirici basılan düğmeyi
sokete tek satır JSON olarak yollar: `{"surum":2,"id","karar":"evet"|"hayir","anahtar","sohbet":<int>}`; yazılan kod için
`{"surum":2,"id","karar":"kod","anahtar":<Onayla anahtarı>,"kod":"dddd","sohbet":<int>}`. Yanıt:
`{"sonuc":"onaylandi|reddedildi|kod_gonderildi|tus|yanlis_kod|suresi_doldu|kilitli|gecersiz|kapandi","kalan_deneme":N,"hane":N}`.
`ozet_sha256` = `surum, id, baslik, metin, baglam, cihaz, seviye, olusturma, bitis` alanlarının sıralı anahtarlı, boşluksuz
JSON'unun SHA-256'sı.
