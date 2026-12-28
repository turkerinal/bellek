# Kasa kutusu: başka cihazdaki ajana iş vermek (S-198)

`bellek kutu` iki cihazınız arasında ajan işi, durum, ileti ve onay taşır. Yol, kasanın GitHub'daki özel deposudur: SSH, aynı ağ
ya da açık port gerekmez. Her cihaz depoda yalnız kendi kutusunu (`refs/bellek-kutu/<cihaz>`) yazar. Kutu imzalı tek bir
dosyadır ve yenisi eskisinin yerine geçer; kasanın dallarına commit eklenmez.

## Tek komutla kurulum

Yeni Linux cihazını ana cihazdan, orada bir şey çalıştırmadan kurar ve eşleştirir:
`./bellek cihaz kur <kullanıcı@adres> --ad <ad>`. SSH anahtarınız o cihazda tanımlı olmalıdır (`ssh-copy-id`). Komut önce
yapılacakların ve atlanacakların tam listesini gösterir, tek PIN onayı ister; yarıda kalırsa aynı komut sürdürür. `--plan` yalnız
listeyi gösterir, `--hesapsiz` hesap girişlerini atlar. Belirteç, çerez ve bot anahtarı kopyalanmaz.

Yarıda kalan kurulumdan vazgeçmek için aynı komuta `--geri-al` ekleyin. Yalnız o kurulumun eklediği izinler, GitHub depo anahtarları,
klasörler, programlar, servisler ve hesap girişleri kaldırılır. Önceden var olan ya da sizin değiştirdiğiniz dosyalar ve gönderilmemiş işi
olan klasörler kalır, raporda yazılır. Bitmiş kurulum bu komutla geri alınmaz.

Varsayılan kapsam ana cihazla aynı yetenektir:

- Dört ajan da iş alır; projesiz işte de dosya yazar ve komut çalıştırır.
- Silme, yayınlama, para ve güvenlik işleri ana cihazın Telegram botundan size sorulur.
- Kendi GitHub hesabınızdaki projeler indirilir. Gizli her depoya yalnız o depoyu açan ayrı bir anahtar eklenir; herkese açık depolar
  yalnız okunur. Uzak deposu olmayan proje taşınmaz.
- `rg`, `jq`, `gh`, `node` eksikse yönetici yetkisi olmadan kurulur.

`--dar` bunları kapatır: yalnız Claude, projesiz iş salt okunur, proje yok. Kalan farkı ve nedenini `./bellek cihaz fark <ad>` gösterir.
Codex elle güncellenip yanındaki iki program eski kalırsa bunu `cihaz fark` ve `doctor` bildirir, `cihaz kur` yeniler.

## Elle kurulum

İki cihazda da kasa senkronu açık ve cihaz tanıtılmış olmalıdır. Hiçbir izin varsayılan olarak açık değildir.

1. Her iki cihazda `./bellek kutu kur`: imza anahtarı üretir, açık yarısını ve öteki cihazda yazılacak komutu gösterir.
2. Her iki cihazda ötekini ekleyin: `./bellek kutu es-ekle <ad> --anahtar '<açık anahtar>'`. O cihazdan **iş de alınacaksa**
   `--is-al` ekleyin. PIN düzeyinde sorulur; parmak izini karşılaştırın.
3. İş alacak cihazda ajanlara izin verin: `./bellek kutu izin claude,agy` (kapatmak: `./bellek kutu izin kapali`).
4. İş alacak cihazda, yazılabilecek her proje için:
   `./bellek kutu proje <ad> --yol <klasör> --dal main --test "python3 -m unittest" --gonder --birlestir`.
   Klasör yoksa `--uzak <özel depo adresi>` ile klonlanır. Kaldırmak: `./bellek kutu proje <ad> --cikar`.
5. Her iki cihazda `./bellek kutu servis-kur`: kullanıcı servisi (Linux). Oturum kapalıyken de çalışması için
   `loginctl enable-linger` gerekir. Servissiz sistemde `./bellek kutu calis` komutunu siz başlatırsınız.

`./bellek kutu es-cikar <ad>` güveni, `./bellek kutu servis-kaldir` servisi kaldırır.

## İş vermek

`./bellek kutu ver <cihaz> --ajan claude --proje <ad> --baslik "Kısa ad" --metin "Yapılacak iş"`. `./bellek kutu durum`
cihazların açık olup olmadığını ve işleri gösterir; `./bellek kutu iptal <iş>` durdurur.

- Projesiz iş **salt okunurdur**.
- Projeli iş `is/<iş>` dalında, ayrı bir çalışma klasöründe yapılır; sizin klasörünüze dokunulmaz. Bitince hedef dalın son
  hâli alınır, `--test` komutu koşar, geçerse hedef dala zorlamasız gönderilir.
- Çakışma ya da kalan test hedef dalı değiştirmez. Dal korunur; `--devam <iş>` aynı daldan sürdürür.
- Bir iş yalnız bir kez başlar. Cihaz iş sürerken kapanırsa iş `kesildi` olur, kendiliğinden yeniden çalışmaz.
- Cihaz kapalıysa iş sırada bekler (varsayılan 24 saat, `--sure`), sonra düşer.

Gizli olduğu doğrulanamayan depoya sonuç gönderilmez. Sır içeren iş, özet ya da fark yazılmaz.

## Gecikme

Servis iş, ileti ya da onay açıkken 8, boşta 30 saniyede bir yoklar; ağ süresi buna eklenir. 11 dakika haber alınmayan cihaz
kapalı sayılır. Bu yoklama kasa senkronunun aralığından ayrıdır ve kayıtları eşitlemez.

## İç eylemler

Telegram botu ve uydu aracısı kullanır: `bellek kutu ilet`, `bellek kutu gelen`, `bellek kutu gordu`, `bellek kutu bildirildi`,
`bellek kutu onay-koprusu`; `bellek cihaz kur`: `bellek kutu esle-bilgi`, `bellek kutu esle-kabul`. Elle gerekmez.

Riskler: [RESIDUAL-RISK.md](RESIDUAL-RISK.md) OC-10 – OC-14.

### Doğrudan açılan oturumlar

Eşleşmiş cihazlar `kutu durum --json` içinde son 24 saatin en çok 30 oturumunu görebilir.
Kasadaki oturumları bellek kancaları yazar. Kancalar başka klasörde yüklü değildir; oradaki oturumlar yayın anında
aracın kendi yerel deposundan salt okunur okunur (OpenCode, Claude Code, Codex, agy).
Listelenmeyenler: alt ajanlar, devredilen, kutudan gelen ve zamanlanmış işler, ilk mesajında `[kaydetme]` geçenler,
sistemin geçici dizini ile yolunda `tmp`, `temp`, `.cache`, `test` ya da `tests` klasörü bulunan yerler.
Başlık sabit konu etiketlerinden üretilir; kasa dışında klasörün yalnız son adı, sır maskesinden geçirilerek eklenir
(ev dizini `~`). Tam yol, ilk mesaj ve konuşma metni gönderilmez. Yalnız tanınan kısa sonuç cümleleri aktarılır.
Olaylar `.index` içinde kalır; özet mevcut imzalı yayına eklenir. Normalde 5 dk yayın ve 30 sn
yoklama aralığı vardır. Son etkinliği 10 dakikayı geçen açık tur bilinmiyor sayılır.
