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
| Sınıra kalan pay (`compaction.buffer`) | **%60** | opencode'da model başına pay yok; tek değer büyük ve küçük pencereyi dengeler. %60 ile 1M ~400K'da, 256K ~105K'da sıkışır. %75'te 256K modeller ~65K'da sıkışıyordu: sıkıştırma sonrası bağlam ~31K olduğundan alt ajanlar 5–14 istekte bir sıkışıyordu (ölçüm 2026-12-19). %50, 1M'yi 524K'ya bırakır |
| Korunan son bağlam (`keep.tokens`) | **30.000** | Korunan + sistem + özet eşiğin altında kalmalı; yoksa eşiğe hemen yeniden dayanır (sıkıştırma döngüsü). Küçük pencerede bellek bunu kendisi düşürür |
| Arka planda sıkıştır (`compaction.background`) | **açık** (V2 varsayılanı) | Özet eşikten önce yazılır, ondan sonraki konuşma olduğu gibi kalır (ölçüm: Claude Agent sıkıştırma sonrası ~61K): kayıp azalır, oturum beklemez. Kullanılmayan özet token harcar. Eski `experimental.background_compaction` V2'de etkisizdir, bellek onu kaldırır |
| Otomatik model yönlendirme | kapalı | Oturum ortasında model değişince yeni model bütün geçmişi tam fiyatla okur (her modelin önbelleği ayrıdır) |

Ölçülen gerçekler:

- **Sıkıştırma ayarları Claude Agent oturumlarına da uygulanır** (ölçüm 2026-12-05, opencode 2.4.3: 14 günde 47
  `claude-agent` otomatik sıkıştırması, hepsi ~249K'da, yani %75 boşluklu 1M pencere). Önceki ölçüm (opencode 2.3.0)
  hiç bulmamıştı; bu değişti. Bu yüzden bellek, OpenChamber ve `claude` CLI varsa Claude Agent penceresini de hesaba
  katar. opencode'da tek bir küresel `compaction.buffer` var; model başına değer yok.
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

**bellek bu tabloyu kendisi kurar** (0.63.0): makinede OpenChamber ya da OpenCode fark edilir edilmez (ayar dosyaları
varsa) önerilen değerler yazılır, elle girilecek bir şey yok. Bu `bellek setup`'ta, `bellek update`'ten sonra ve oturum
başında olur (arka planda, en sık 6 saatte bir; sonradan kurulan OpenChamber da böylece yakalanır). Ayrıntılar:

- `keep.tokens` modellerinizin pencerelerinden hesaplanır: en çok 30.000, küçük bir pencere döngüye girecekse daha az.
  `compaction.buffer` yalnız büyük (≥500K) pencere varsa %60 yapılır; yoksa opencode varsayılanı kalır.
- Sıkıştırma anahtarları `~/.config/opencode/opencode.json`'a yazılır (yedek `opencode.json.bellek-yedek-*`, öteki
  anahtarlara dokunulmaz; yorumlu/okunamayan dosya bırakılır). Sıcak tutma ve araç anahtarları OpenChamber açıksa kendi
  yerel ucundan, kapalıysa yedekli olarak dosyasına yazılır. OpenChamber arayüz parolasıyla çalışıyorsa ucu 401 döner:
  bellek oturum açmaz, ayarlar bekler ve OpenChamber bir sonraki kapalı olduğunda yazılır (herhangi bir oturum başı,
  gece işi ya da güncelleme). Bekleyeni `bellek doctor` gösterir.
- **Sizin değişikliğiniz kazanır.** bellek yazdığını hatırlar (`~/.config/bellek/openchamber.json`); bir değeri sonradan
  siz değiştirirseniz ona dokunmaz, yalnız bildirir. `./bellek openchamber --uygula` hepsini öneriye geri çeker.
  Otomasyonu kapatmak: `BELLEK_OPENCHAMBER=0` (kurulumda `--no-openchamber`).
- Otomatik model yönlendirme OpenChamber'da varsayılan kapalıdır; bellek ona dokunmaz, açıksa `bellek doctor` uyarır.

## bellek'in kendi bağlamı ve önek önbelleği

2026-12-07 ölçümü (OpenCode 2.4.3, DeepSeek, 4 turluk oturumlar): oturum içinde kart önbelleği hiç kırmadı, ama **yeni
oturumun ilk turu neredeyse tamamen önbelleksizdi** (12,7–13,3K token). Nedeni: kart oturumlar arasında yalnız sona yakın
`Session id:` satırında farklıydı. Bundan sonra:

- **Kart, vault değişmedikçe oturumlar arasında byte-aynıdır.** Oturum kimliği artık kartta değil, kartın hemen ardından
  gelen küçük ayrı bir bloktadır (OpenCode: `bellek-kart`tan sonra yazılan kendi instruction entry'si `bellek-oturum`;
  Claude Code, agy ve öteki hostlar: oturum başı bağlamının son satırı). Kart `--session <SESSION_ID>` der, değer blokta.
  Kartı hâlâ değiştirenler vault değişiklikleridir (yeni kayıt, dikkat satırı, tek seferlik sistem notu, senkron hatası saati).
- **Tur bağlamı yalnız bu oturumda henüz gösterilmemiş kayıtları gönderir.** Kartta ya da önceki turda gösterilen kayıt
  yeniden gönderilmez; metni o zamandan beri değişen kayıt (aynı kimlik ya da yerine yazılan kayıt) yeni sayılır. İkinci
  listeden itibaren başlık, önceki kayıtların geçerli kaldığını söyler. Yeni kayıt yoksa hiçbir şey gönderilmez.
- OpenCode eklentisinin oturum izleyicisi sınırlıdır (`BELLEK_MAX_SESSIONS`, varsayılan 256): en uzun süredir boşta olan
  oturum düşer, geri gelirse kartını yeniden alır.

Beklenen etki (henüz yeniden ölçülmedi): yeni oturumun ilk turu kart önekini (~2,5K+ token; sağlayıcı sonrasını da
önbelleğe alıyorsa daha fazla) yeniden yazmak yerine önbellekten okur; oturuma özgü kısım ~40 token.
