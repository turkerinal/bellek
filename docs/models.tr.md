# İşe göre model (`bellek model`)

Devredilen ve zamanlanmış işler eskiden her aracın kendi varsayılan modelinde koşardı. `bellek model` bunun yerine küçük
bir tablo tutar: **bu cihazda** hafif, orta ve güçlü işi hangi model yapar. Elinizdeki araçları okur, değişiklik önerir ve
siz evet demeden tablonuzu değiştirmez.

```bash
./bellek model                         # tablo, kotalar, öneriler
./bellek model durum --json            # aynısı, makine okuması için
./bellek model onayla hepsi            # bütün önerileri uygula (tek öneri: onayla <kimlik>)
./bellek model reddet <kimlik>         # bunu bir daha önerme
./bellek model sec hafif haiku         # kendi seçiminiz; öncekiler yedek kalır
./bellek model sec orta sonnet#high,codex:gpt-6.2-sol   # sırayı baştan yaz
./bellek model geri                    # son değişikliği geri al (yinelerseniz daha öncesine gider)
./bellek model liste [hafif|orta|guclu]   # seçilebilen modeller
./bellek model tara                    # araçları şimdi yeniden oku
./bellek model coz hafif               # şu an hangisi koşar, hangisi neden atlanır
```

Ajanınıza da söyleyebilirsiniz ("hafif işlerde Haiku kullan") ya da Telegram botundaki `/kademe` sayfasını
kullanabilirsiniz ([bellek-extra](https://github.com/turkerinal/bellek-extra)).

## Üç kademe

| Kademe | İş | İlk öneri |
|---|---|---|
| `hafif` | özet, tarama, listeleme | çıktı fiyatı 1M token için 3 dolara kadar olan en ucuz güncel model, orta efor |
| `orta` | kod, hata düzeltme, araştırma | 15 dolara kadar olan en iyi güncel model, orta efor |
| `guclu` | mimari, inatçı hata, güvenlik | 15 doların üstündeki en ucuz güncel model, düşük efor |

Her kademe en çok dört modellik sıralı bir listedir; öneriler kota havuzu başına bir model koyar. Fiyat herkese açık API liste fiyatıdır ve yalnız
ağırlık ölçüsü olarak kullanılır; abonelikte ödediğiniz para ya da kotanızın tam hesabı değildir.

## Tablo nerede kullanılır

- `bellek devret --kademe hafif "İŞ"` aracı, modeli ve eforu seçer. Çağıran araç, kotası %95 ve üstü dolu modeller ve
  girişi düşmüş araçlar atlanır.
- `bellek devret --to codex --kademe orta "İŞ"` aracı sizin seçtiğiniz gibi bırakır, o kademedeki modelini alır. `--model`
  ve `--efor` her zaman üstündür.
- `bellek zamanla ekle AD … --kademe hafif` ya da var olan iş için `bellek zamanla kademe AD --kademe hafif`. Model her
  koşuda tablodan okunur; tabloyu sonradan değiştirince iş de değişir. Onayınızı gerektiren iş (`--yaz`, `--web`,
  `--on-betik`) o onayda adı yazan araçların dışına çıkmaz. Zamanlanmış iş Codex ile koşmaz.
- Siz model söylemediyseniz ajanlara devrederken kademeyi yazmaları söylenir.

İçinde bulunduğunuz sohbetin modelini, gece denetiminin kendi zincirini (`BELLEK_LLM_ZINCIR`) ve tek seferlik
`bellek web` işlerini değiştirmez.

## Gün içinde kota biterse

Geçiş kendiliğinden olur ve onay istemez, çünkü geçicidir: tablonuz değişmez.

- **İş başlamadan:** sıradaki modelin kotası, son okuma 10 dakikadan eskiyse kendi aracından okunur (model çağrılmaz).
  Doluysa iş, kotası olan sıradaki modele gider. Kota açılınca eski sıraya dönülür.
- **İş çalışırken:** model sınıra takılırsa iş sıradaki modele geçer. Salt okuma işi baştan koşar. `--mode yaz` işi kalan
  yerden sürer: yeni modele ne olduğu ve önce var olan değişikliklere bakması söylenir.
- **Zamanlanmış işler** de böyle davranır, tek ayrımla: başlamış bir yazma işi, başında kimse yokken başka modele
  devredilmez; size bildirilir.
- **Kademenin bütün modelleri doluysa** o iş için bir üst kademe kullanılır. İş kendiliğinden daha zayıf kademeye düşmez.
  Üst kademeler de doluysa `devret` başlamaz, ilk hangi modelin ne zaman açılacağını yazar; zamanlanmış iş ilki 30
  dakika sonra, sonra artan aralıklarla en çok 6 kez yeniden denenir.

`bellek model` dolu modeli açılış saatiyle ve şu an hangi modelin kullanıldığını gösterir. Kota bildirmeyen araçta bir
`devret` işinin aldığı ret, modeli bir saat kapatır. Bunların hiçbiri için `bellek model tara` gerekmez.

## Araçlarınızı nasıl öğrenir

Günde bir kez, oturum başlarken, ayrı bir arka plan süreci kurulu her araca kendi model listesini, plan kotasını ve giriş
durumunu sorar. **Model çağrısı yapmaz**; bellek belirteç ya da çerez dosyası okumaz.

| Araç | Modeller | Kota |
|---|---|---|
| Claude Code | `claude -p` denetim isteği | aynı istek |
| Codex | `codex app-server` | aynı |
| Antigravity (`agy`) | `agy models` | `agy -p "/usage"` |
| OpenCode 1.x, 2.x | `opencode models` (1.x) ya da kendi arka plan servisi (2.x, kapalıysa açılır) | 2.x plan sınırları |

Fiyat ve çıkış tarihi haftada bir `models.dev`deki herkese açık listeden gelir (OpenCode'un kendi kopyası varsa o okunur);
istek sizinle ilgili hiçbir şey taşımaz. Liste yoksa tarama yine çalışır ama fiyatı bilinmeyen model önerilmez.

Sonuç cihazda kalır: `~/.local/state/bellek/model/`; tablonuz `~/.config/bellek/model.json`. Cihazlar farklı olduğu için
ikisi de kasada değildir. Kota yüzdeleri anonim [kullanım istatistiğine](usage-stats.tr.md) eklenir.

## Ne zaman değişiklik önerir

- aynı ailenin daha yeni, aynı fiyatta ya da daha ucuz modeli çıkınca;
- tablonuzdaki model ya da araç kalkınca (yalnız yanıt vermeyen araç bir şeyi değiştirmez);
- ilk modelin kotası son 14 günün en az 3 gününde %80'i aşmış ve başka bir havuz rahatsa: sıra değişir;
- kademede başka kota havuzundan yedek yoksa.

Kademe için Claude.ai ve ChatGPT oturumları, kota havuzu görülen agy modelleri ve OpenCode Go kullanılır.
Kullanım geçmişi ödeme izni vermez. Token başına ücretli modeller otomatik seçilmez. Bunları yalnız ilgili işte
açıkça `--model` ile seçin. Hesap değişince taramayı yenileyin. Uygun model yoksa kademeli iş başlamaz. Siz bir kademe
için karar verene dek `--kademe` önerilen sırayı kaydetmeden kullanır; öneriyi reddederseniz kullanmaz. Bir öneri sohbette
en çok üç kez, en az üç gün arayla söylenir; reddettiğiniz öneri aynı modellerle geri gelmez.

`bellek model` kendi kayıtlarınızdan bir ölçüm de gösterir: son 30 günde devredilen kaç iş hangi kademede koştu, kısa olanlar
hafif modelde yaklaşık ne tutardı.

`BELLEK_MODEL_TARA=0` günlük taramayı, sohbetteki öneriyi ve iş öncesi kota okumasını kapatır; `bellek model tara` elle yine çalışır.

## Sınırlar

- Kademeyi işi veren seçer; bellek işin zorluğunu tahmin etmez.
- Uzun ömürlü belirteçle giriş yapılmış `claude` kota bildirmez; o zaman yalnız "sınıra ulaşıldı" retleri sayılır.
- Claude Code, OpenCode 2 ve `agy`nin kota çıktısı belgelenmiş bir arayüz değildir, değişebilir. Okunamazsa kota
  bilinmiyor sayılır, model kullanılabilir kalır.
