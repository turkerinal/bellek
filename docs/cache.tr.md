# Önbellek, sıcak tutma ve sıkıştırma: önerilen ayarlar

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

Token'ın çoğu modelin cevabına gitmez. Her istekte bütün konuşma yeniden gönderilir. Ölçüm (bu kurulum, 30 gün,
33.600 istek): girdinin **%95,5'i önbellekten okunan geçmiş**, çıktı %0,6. Bu yüzden asıl tasarruf geçmişi kısa ve
önbelleği sıcak tutmaktır; kısa cevap istemek çok az kazandırır. Ayarlar şunlara dayanır: OpenChamber 2.7.0 kodu
(`session-warming/runtime.js`), opencode 2.3.0 belgeleri (warming, compaction) ve kullanıcının `opencode.db` ölçümü.

| Ayar (OpenChamber → Ayarlar → Varsayılanlar) | Öneri | Neden |
|---|---|---|
| Boştaki oturumları sıcak tut | **Seçilen oturumlar** | "Tüm oturumlar" opencode'un genel `warming`'idir ve modelin `cache.ttl`'i yoksa **her** boştaki oturuma 4 dakikada bir tam bağlam pingi atar. Seçilen oturumlar kipi Claude aboneliğinin 1 saatlik önbelleğini kendisi bilir ve pingi 54. dakikada atar |
| Sıcak tutma süresi | **1 saat** | Tek ping (54. dk) önbelleği ~1 sa 54 dk açık tutar. 2–3 saat her ek saatte bir ping daha atar. Bu kadar uzun molada oturumu kapatıp bellek kartıyla yeni oturum açmak daha ucuz: ~20K yeni bağlam, 100K+ geçmişin yeniden yazımı değil |
| Hangi oturum sıcak tutulur | Yalnız **Claude Agent** ve dönülecek iş | Ping, bir oturumun önbelleğe alınmış öneki tazeler. Ping başına maliyet önekin okunmasıdır (~0,05–0,1×); soğuk dönüşte önek yeniden yazılır (1 saatlik yazım 2×). İş bittiyse sıcak tutma, oturumu kapat |
| Otomatik sıkıştır | açık | Kapalıyken sınıra gelen oturum hatayla durur |
| Sınıra kalan pay (`compaction.buffer`) | **%75** | 1M pencerede %50, sıkıştırmayı 524K'ya bırakır. %75 ile 1M ~262K'da, 512K ~131K'da, 256K ~65K'da sıkışır |
| Korunan son bağlam (`keep.tokens`) | **30.000** | %75 ile 256K'lık modeller 65K'da sıkışır. 50K korunan + sistem + özet eşiğe hemen yeniden dayanır (sıkıştırma döngüsü) |
| Arka planda sıkıştır (deneysel) | kapalı | Kullanılmayan özet de token harcar. Kazancı yalnız bekleme süresi |
| Otomatik model yönlendirme | kapalı | Oturum ortasında model değişince yeni model bütün geçmişi tam fiyatla okur (her modelin önbelleği ayrıdır) |

Ölçülen gerçekler:

- **Sıkıştırma ayarları Claude Agent oturumlarına uygulanmaz.** Claude Agent bağlamını Claude Code içinde kendisi
  yönetir; opencode.db'deki 157 sıkıştırmanın hiçbiri `claude-agent` değil. Ayarlar yalnız opencode'un kendi
  sağlayıcılarını etkiler. Claude tarafında araç: iş bitince yeni oturum açmak.
- **Ölçülen barındırılan bir sağlayıcının önbelleği ~10–15 dakikada söner** (sabit TTL yayımlamıyor). İki istek arası sürede isabet oranı:
  <5 dk %95+, 5–10 dk %93, 10–15 dk %79, 15–30 dk ~%57, 30–45 dk %32, 60 dk üstü %0. Önbellekten okunan girdi
  günlük kotaya "azaltılmış ağırlıkla" sayılır (`/v1/quota` belgesi; oran yayımlanmıyor). Ağırlık bilinmediği için
  Bu tür oturumları sıcak tutma. Tutacaksan pingi varsayılan 4 dakikalık aralıkta bırak: kontrollü testte
  5 dakikalık aralıkta isabet 6'da 2'ye düşüyordu; daha uzun aralıkta her ping tam bağlam yakar.
- 30 günlük oturumların en uzun %10'u token'ın %63'ünü yaktı. Claude Agent token'ının %61'i 150–300K'lık bağlamlarda.

Alışkanlıklar (ayarla çözülmeyen kısım):

1. **İş bitince yeni oturum.** Eski işin geçmişi yeni işe bir şey katmaz, yalnız her turda yeniden okunur. bellek'in
   oturum kartı ve `Last-Session` devri bu geçişi ucuzlatmak için var.
2. **Modeli ve düşünme düzeyini oturumun başında seç.** Oturum ortasında model değiştirmek önbelleği sıfırlar.
   Ucuz modele geçeceksen yeni oturum aç.
3. **Molayı oturumun sonuna denk getir.** Claude aboneliğinde önbellek 1 saattir. Uzun moladan önce işi bitir ya da
   `/compact` çalıştır. Moladan sonra sıkıştırmak en pahalısıdır: önce bütün geçmiş soğuk okunur.
4. **Büyük çıktıyı bağlama sokma.** Log ya da test çıktısının tamamını değil, `grep` ve `tail` ile süzülmüş hâlini
   oku. opencode `tool_output` (varsayılan 2000 satır / 50 KB) aşan çıktıyı diske yazar, bağlama yalnız önizleme girer.
5. **Keşfi alt ajana ver**, her işe ajan ordusu kurma. Alt ajan toplamda ucuz değildir, ana oturumu hafif tutar.
6. **Sabit yükü küçült.** Kullanılmayan araç ve skill tanımları her tura yazılır (`bellek openchamber --uygula`).

`bellek openchamber` ve `bellek doctor` bu tablodan sapmayı denetler: genel sıcak tutma + `auto` aralık, 1 saati aşan
süre, büyük pencerede 300K üstü sıkıştırma eşiği, sıkıştırma döngüsü riski, kapalı otomatik sıkıştırma. Bunları
bellek değiştirmez, yalnız önerir; değeri OpenChamber ayarlarından sen girersin.
