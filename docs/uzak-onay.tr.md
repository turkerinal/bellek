# Uzak onay: ekrandaki onayları Telegram'dan iki aşamalı vermek (S-139)

Bellek bazı işler için modelin cevaplayamayacağı bir kanaldan onay ister: sudo bakım eylemleri (`bellek yetki
calistir`), GitHub yedeği ve otomatik senkron, cihaz rolleri ve Telegram düğmesiyle gelen `commit --onayla`
(politika, günlük, motor, şüpheli dosya). Bu onaylar bugüne kadar yalnız masaüstü penceresinden ya da etkileşimli
terminalden verilebiliyordu. Uzak onay açıkken aynı soru Telegram'a da gider ve iki aşamada yanıtlanır:

1. **Düğme:** Telegram yönlendiricisi isteğin özetini (ne, hangi komut/dosya, hangi cihaz, bitiş saati, özet kodu)
   gösterir; ✅ Onayla ya da ❌ Reddet.
2. **PIN:** Onayla'dan sonra kurulumda belirlediğiniz PIN sorulur. PIN mesajı asistana gitmez ve okununca
   sohbetten silinir. PIN'i bot değil bellek doğrular.

Masaüstü penceresi ya da terminal de varsa ikisi aynı anda sorar; **ilk gelen yanıt kazanır**, öteki kapanır.
Ne masaüstü ne terminal varsa (kiralık uzak PC, yalnız Telegram) soru yalnız Telegram'dan sorulur.

## Açma ve kapatma (kendi terminalinizde)

```
./bellek uzak-onay kur --sohbet <telegram-sohbet-kimliğiniz>
./bellek uzak-onay durum
./bellek uzak-onay kapat
./bellek uzak-onay bekleyenler   # yanıt bekleyen istekler
```

`--sohbet` verilmezse `kur` bilinen Telegram sohbetlerini (yönlendiricinin eşleştiği sohbet, mevcut ya da eski ayar)
numaralı listeler; numarayla seçersiniz (Enter ilkini alır, virgülle birden çok) ya da kimliği elle yazarsınız. Liste
yalnız öneridir, seçim sizindir. `kur` PIN'i iki kez sorar (12–64 karakter, harf ve rakam karışık, en az 6 farklı karakter, boşluksuz), ardından
root adımı için sudo kendi hesap şifrenizi ister (bellek şifreyi görmez, saklamaz). 0.87–0.88 ile kurduysanız eski
ayar artık okunmaz, uzak onay kapalı görünür: `kur`u bir kez yeniden çalıştırın; eski dosya silinir. Sohbet kimliği, yönlendiricinin
eşleştiği sohbettir (`~/.local/state/telegram-yonlendirici/durum.json` içindeki `chat_id`; `kontrol` yalnız
eşleşip eşleşmediğini söyler). İsteğe bağlı `--omur 60…1800` istek ömrünü
saniye olarak ayarlar (varsayılan 600 = 10 dk). Telegram yönlendiricisi 0.7.1 ya da sonrası gerekir (0.7.0 eski ayar yolunu okur ve istekleri duyurmaz); başka ayar
gerekmez. `kur` ve `kapat` ajan oturumundan çalışmaz.

## Güvenlik özellikleri

- **Varsayılan kapalı.** Ayar dosyası (`/etc/bellek-uzak-onay.json`) yoksa hiçbir şey değişmez.
- **Güven kaynağı root'a ait (S-141).** Ayarın yeri sabittir; ortam değişkeni, `HOME` ya da `XDG_*` onu değiştiremez.
  Dosya ve dizini root'a ait, başkasınca yazılamaz ve düzenli dosya değilse, ya da süreç ayrı bir kullanıcı ad
  alanındaysa (`unshare -r`, ayrıcalıksız kapsayıcı) uzak onay kapalı sayılır. Dosya var ama güvenilmezse ya da
  ad alanı doğrulanamıyorsa Telegram'dan `commit --onayla` da reddedilir (tek düğmeli kanala düşülmez).
- **Yalnız izinli sohbet.** Yanıt, ayardaki sohbet kimliklerinden biri adına gelmelidir; bot da yalnız eşleşmiş
  sohbete duyurur.
- **Tek kullanımlık, kısa ömürlü, içeriğe bağlı.** Her istek rastgele 128 bitlik kimlik ve isteğin tam içeriğinin
  SHA-256 özetini taşır. Yanıt kimliği ve özeti aynen tekrarlamalıdır: başka isteğe taşınamaz. İlk geçerli karar
  soketi kapatır ve dosyayı siler: yeniden oynatılamaz. Süresi dolan istek RET'tir.
- **PIN düz metin saklanmaz.** Yalnız scrypt türevi (n=2^15, r=8, tuz 16 bayt) tutulur.
- **Deneme sınırı.** İstek başına 3 yanlış PIN isteği yakar (RET). 15 dakikada toplam 5 yanlış PIN kanalı 15 dakika
  kilitler; kilitliyken doğru PIN de geçmez.
- **Ret PIN istemez** (güvenli yön). Hiçbir istek kendiliğinden onaylanmaz; botun "tam yetki" kipi de bu akışa
  dokunmaz.
- **Denetim.** Açılış, onay, ret, yanlış PIN, kilit, süre dolumu ve ekrandan yanıt `~/.local/state/bellek/uzak-onay/
  denetim.jsonl`e, vault biliniyorsa denetim sayacına (`uzak_onay`) yazılır.
- Kabuk kapısı ayar dosyasını sır dosyası sayar (`sir_okuma`); kapının kipi değişmedi.

## Tehdit modeli

Korunan: ajanın (ya da istem enjeksiyonuyla yönlendirilen bir modelin) kendi isteğini kendisi onaylaması; başka bir
isteğin onayının bu isteğe taşınması; eski bir onayın yeniden kullanılması; Telegram sohbetine erişen başka birinin
PIN bilmeden onay vermesi; PIN'in sohbet geçmişinde kalması.

Kalan riskler (dürüstçe):
- Aynı kullanıcı olarak **keyfi kod çalıştırabilen** bir süreç ayarı değiştiremez, ama PIN'in scrypt türevini okuyup
  çevrimdışı PIN deneyebilir (motor PIN'i kullanıcı olarak doğruladığı için dosya kullanıcının grubuna okunurdur),
  kullanıcıya ait deneme kilidini silebilir ve motorun değiştirilmiş bir kopyasını çalıştırabilir. Bu, masaüstü
  penceresine otomasyonla tıklayabilmesine denktir; savunma kabuk kapısıdır. Uzun ve rastgele bir PIN seçin.
- Çok kullanıcılı bir makinede hesaplar ortak birincil grup kullanıyorsa (ör. `users`), ayar dosyası 0640 olduğu için o
  gruptaki öteki kullanıcılar da PIN türevini okuyabilir. Böyle bir makinede hesabınıza özel birincil grup kullanın.
- Bot belirteci çalınırsa saldırgan güncellemeleri botla yarışarak okuyabilir; PIN mesajı silinse de o anda
  görülebilir. Bot belirtecini sır gibi saklayın.
- Ajan sokete `hayir` gönderip isteği reddedebilir ya da yanlış PIN ile kanalı kilitleyebilir: bu yalnız hizmet
  engellemedir, onay vermez; masaüstü ve terminal yolu çalışmaya devam eder.
- Kiralık bir uzak PC'nin sahibi (root) her şeyi görebilir; bu kanal ona karşı koruma sağlamaz.

## Protokol v1 (motor ↔ yönlendirici)

Kuyruk: hesabın ev dizininde `~/.local/state/bellek/uzak-onay/` (0700; ortam değişkeniyle taşınamaz). İstek dosyası
`istek-<id>.json`: `surum, id, baslik, metin, baglam, cihaz, olusturma, bitis, bitis_ts, ozet_sha256, soket`.
Soket dinlemeye başladıktan sonra yazılır, karar ya da süre sonunda silinir. İstemci sokete tek satır JSON yollar:
`{"surum":1,"id","ozet_sha256","karar":"evet"|"hayir","sohbet":<int>,"pin":"…"}` (pin yalnız evet'te). Yanıt:
`{"sonuc":"onaylandi|reddedildi|yanlis_pin|suresi_doldu|kilitli|gecersiz|kapandi","kalan_deneme":N}`.
`ozet_sha256` = `surum, id, baslik, metin, baglam, cihaz, olusturma, bitis` alanlarının sıralı anahtarlı, boşluksuz
JSON'unun SHA-256'sı.
