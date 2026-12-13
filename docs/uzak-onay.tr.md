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

`kur` PIN'i iki kez sorar (8–64 karakter, en az 3 farklı karakter, boşluksuz). Sohbet kimliği, yönlendiricinin
eşleştiği sohbettir (yönlendiricinin `kontrol` çıktısında görünür). İsteğe bağlı `--omur 60…1800` istek ömrünü
saniye olarak ayarlar (varsayılan 600 = 10 dk). Telegram yönlendiricisi 0.7.0 ya da sonrası gerekir; başka ayar
gerekmez. `kur` ve `kapat` ajan oturumundan çalışmaz.

## Güvenlik özellikleri

- **Varsayılan kapalı.** Ayar dosyası (`~/.config/bellek/uzak-onay.json`, 0600) yoksa hiçbir şey değişmez.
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
- Aynı kullanıcı olarak **keyfi kod çalıştırabilen** bir süreç ayar dosyasını kendi PIN'iyle yeniden yazabilir ya
  da scrypt türevine çevrimdışı PIN denemesi yapabilir. Bu, masaüstü penceresine otomasyonla tıklayabilmesine
  denktir; savunma kabuk kapısıdır (sır okuma sınıfı zorlamaya alındığında ayar okunamaz). Uzun PIN seçin.
- Bot belirteci çalınırsa saldırgan güncellemeleri botla yarışarak okuyabilir; PIN mesajı silinse de o anda
  görülebilir. Bot belirtecini sır gibi saklayın.
- Ajan sokete `hayir` gönderip isteği reddedebilir ya da yanlış PIN ile kanalı kilitleyebilir: bu yalnız hizmet
  engellemedir, onay vermez; masaüstü ve terminal yolu çalışmaya devam eder.
- Kiralık bir uzak PC'nin sahibi (root) her şeyi görebilir; bu kanal ona karşı koruma sağlamaz.

## Protokol v1 (motor ↔ yönlendirici)

Kuyruk: `$BELLEK_UZAK_ONAY_DIZIN` ya da `~/.local/state/bellek/uzak-onay/` (0700). İstek dosyası
`istek-<id>.json`: `surum, id, baslik, metin, baglam, cihaz, olusturma, bitis, bitis_ts, ozet_sha256, soket`.
Soket dinlemeye başladıktan sonra yazılır, karar ya da süre sonunda silinir. İstemci sokete tek satır JSON yollar:
`{"surum":1,"id","ozet_sha256","karar":"evet"|"hayir","sohbet":<int>,"pin":"…"}` (pin yalnız evet'te). Yanıt:
`{"sonuc":"onaylandi|reddedildi|yanlis_pin|suresi_doldu|kilitli|gecersiz|kapandi","kalan_deneme":N}`.
`ozet_sha256` = `surum, id, baslik, metin, baglam, cihaz, olusturma, bitis` alanlarının sıralı anahtarlı, boşluksuz
JSON'unun SHA-256'sı.
