# Onay düzeyleri, PIN ve Telegram'dan onay (S-139, S-144)

> [README](../README.tr.md)'ye dön. English: [uzak-onay.md](uzak-onay.md).

Ajanın yaptığı her iş üç düzeyden birine düşer. Tablo tek yerdedir (`bellek/duzey.py`) ve OpenCode'da, Claude Code'da,
agy'de ve Telegram'da aynıdır.

| Düzey | Kapsamı |
|---|---|
| Onaysız | okuma, proje içi düzenleme, test, yerel commit ve dal işleri, hafıza yazma, vault senkronu, kendi GitHub hesabının deposuna olağan `git push`, kendi depolarınızda geri alınabilir `gh` işleri (PR, konu, etiket, yeniden çalıştırma), geçici, yeniden üretilebilir ya da git'in geri getirebildiği dosyaları silmek |
| Tek dokunuş | geri alınabilir ama geniş etkili: başkasının deposuna gönderim ya da `gh` ile yazma, `gh release create/upload/edit`, `gh repo fork/rename/archive`, `gh workflow …`, gizli depo açan `gh repo create`, vault'ta izin ve kanca dosyalarına dokunmayan git işlemleri, `commit --onayla`, öneri kararları, cihaz ve otomatik senkron ayarı, resmi depodan paket, hedefi çözülemeyen özyinelemeli silme |
| PIN | root komutu, geri alınamaz silme, uzaktaki geçmişi yeniden yazan ya da silen gönderim, depo silmek ya da görünürlüğünü değiştirmek, sırrı ya da vault içeriğini dışarı göndermek, ödeme, onay sisteminin kendisini gevşetmek (`policy.json`, ajan kancaları, `is izin`, `cihaz yonetici-ol`, `cihaz ozel ac`) |

Root komutu ajanın değiştirebileceği kodu çalıştıramaz: sizin kullanıcınızın yazabildiği betik, program, Makefile ya da
çalışma klasörü reddedilir; böyle bir komut, kendiniz çalıştırmanız için size verilir.

Kararsız iş tek dokunuşa, geri alınamıyorsa PIN'e girer.

## Ajan nasıl sorar: `bellek iste`

Kabuk kapısı onaysız komutu geçirir. Üstündeki her şeyde doğrudan çağrıyı reddeder ve ajana sormasını söyler:

```
./bellek iste --neden "<neden>" -- <komut>
```

bellek komutu kendisi sınıflandırır ve açık olan her kanaldan sorar: masaüstü penceresi, terminaliniz ve Telegram. İlk
gelen yanıt kazanır, ötekiler kapanır. Onaydan sonra komut bir kez çalışır. Çalışan şey gördüğünüz şeydir: gönderim
gösterilen commit'lere, `gh` gösterilen depoya (`GH_REPO` verilmiş olsa da) sabitlenir, komutta adı geçen dosyaların
özeti alınır ve yanıttan sonra hepsi yeniden hazırlanıp karşılaştırılır. Arada bir şey değiştiyse çalışmaz. `gh auth`,
`codespace`, `alias`, `config` ve `extension` hiç sorulmaz; gönderim önce gizli bilgi taramasından geçer; vault bu yoldan
gönderilmez. `./bellek github-yaz --neden "<neden>" -- <komut>` aynı komutun eski adıdır.

Seçtiğiniz depoların sürümlerini ajan sormadan yayımlasın isterseniz depoları `policy.json`a siz eklersiniz:
`"onaysiz_yayin": ["sahip/depo"]`. Yalnız `gh release create`, `upload` ve `edit`i kapsar.

## PIN

Bir kez, kendi terminalinizde kurulur: `./bellek pin kur` (değiştirmek için de bu), `./bellek pin durum`,
`./bellek pin kaldir`. 6-12 rakamdır ve root'a ait küçük bir yardımcı (`/usr/local/libexec/bellek-pin`) doğrular: sizin
kullanıcınızla çalışan ajan saklanan özeti okuyamaz, PIN'i çevrimdışı deneyemez. Beş yanlış PIN 15 dakika kilitler; süre
her seferinde uzar, en çok 24 saat. `kur` ayrıca ajanın istediği root komutlarının PIN'le çalışıp çalışamayacağını
sorar; varsayılan hayırdır.

PIN'i masaüstü penceresine, terminal sorusuna ya da bellek'in Telegram'a gönderdiği düğmeli tuş takımına girersiniz.
Tuşlar yalnız o istek için üretilmiş rastgele kodlar taşır: PIN sohbete mesaj olarak yazılmaz, yönlendirici bastığınız
tuşları saklamaz ve günlüğe yazmaz. PIN'i sohbete asla yazmayın.

PIN kurulana kadar PIN düzeyindeki işler Telegram'dan onaylanamaz (nedeni söylenir); masaüstünde ve terminalde uyarıyla
birlikte evet/hayır olarak sorulur.

## Telegram onayını açmak

Varsayılan kapalıdır. Yalnız kendi terminalinizde: `./bellek uzak-onay kur --sohbet <sohbet kimliği>`,
`./bellek uzak-onay durum`, `./bellek uzak-onay kapat` (`--sohbet` verilmezse `kur` bilinen sohbetleri listeler);
`./bellek uzak-onay bekleyenler` yanıt bekleyen istekleri gösterir. telegram-yonlendirici 0.8.0 ya da sonrası, PIN tuş
takımı için 0.9.0 ya da sonrası gerekir. Ayar root'a ait `/etc/bellek-uzak-onay.json` dosyasındadır (S-141); ortam
değişkeni yerini değiştiremez. İsteğe bağlı `--omur 60…1800` istek ömrünü saniye olarak ayarlar.

İstekler tek kullanımlıktır, süresi dolar (varsayılan 10 dakika), içeriğinin SHA-256 özetine bağlıdır ve yalnız izinli
sohbetten yanıt alır. Üç yanlış PIN isteği yakar. 15 dakikada beş yanlış anahtar kanalı 15 dakika kilitler. Onay metni
kesilmez: uzunsa birden çok mesaja bölünür, 14.000 karakteri aşarsa uzaktan sorulmaz. Her olay denetime
(`~/.local/state/bellek/uzak-onay/denetim.jsonl` ve `uzak_onay` sayacı) yazılır; hiçbir istek kendiliğinden onaylanmaz.

## Neyi korumaz

- Tek dokunuş, onay kanalına erişimi kanıtlar; bildiğiniz bir sırrı değil. Sizin kullanıcınızla keyfi kod çalıştırabilen
  bir süreç bot belirtecini okuyup düğme basımı için yönlendiriciyle yarışabilir ya da masaüstü yanıtını taklit edebilir.
  Tek dokunuş bu yüzden yalnız geri alınabilir işler içindir.
- Böyle bir süreç PIN'li işi tek başına onaylayamaz, ama siz girerken PIN'i çalmayı deneyebilir: Telegram her basışı tuş
  takımıyla birlikte bildirir, bot belirtecini okuyup yönlendiriciyle yarışan onu görebilir; sahte bir tuş takımı ya da
  bellek'in değiştirilmiş bir kopyası da PIN isteyebilir. PIN'i yalnız beklediğiniz bir istek için girin; bilgisayarda
  girilen PIN bot belirtecine hiç uğramaz. Şüphede `./bellek pin kur` ile değiştirin.
- Onayladığınız betik dosyasının içeriği mesajda görünmez; adı ve özeti görünür, özet sabitlenir.
- Ajan bilerek yanlış girip PIN'i kilitleyebilir; `./bellek pin kur` yeniden çalıştırılınca açılır.
- Kilidi açık telefonunuzu ele geçiren tek dokunuşluk işleri onaylayabilir, PIN'li işleri onaylayamaz.
- Ortak birincil grup kullanan çok kullanıcılı makinede o gruptakiler ayar dosyasını (belirteç dahil) okuyabilir.
- Kiralık uzak PC'nin sahibi (root) her şeyi görebilir; bu kanal ona karşı koruma sağlamaz.

## Protokol v2 (motor ↔ yönlendirici)

Kuyruk: hesabın ev dizininde `~/.local/state/bellek/uzak-onay/` (0700; ortam değişkeniyle taşınamaz). İstek dosyası
`istek-<id>.json`: `surum, id, baslik, metin, baglam, cihaz, seviye, olusturma, bitis, bitis_ts, ozet_sha256, soket`; sır
içermez. `seviye` `dugme` ya da `pin`dir (0.91-0.92'deki `kod` kalktı). Soket dinlemeye başladıktan sonra yazılır, karar
ya da süre sonunda silinir. Motor mesajı Bot API ile kendisi gönderir (`protect_content` açık; `getUpdates` çağırmaz).
Düğmelerin `callback_data`sı `uo2|<id>|e|<anahtar>` ve `uo2|<id>|h|<anahtar>` biçimindedir (anahtar 22 karakter,
`[A-Za-z0-9_-]`); tuş takımının tuşları da `e` düğmesidir, yönlendirici onlara ayrı davranmaz (Telegram basışla birlikte tuş takımını da bildirir). Yönlendirici basılan düğmeyi
sokete tek satır JSON olarak yollar: `{"surum":2,"id","karar":"evet"|"hayir","anahtar","sohbet":<int>}`. Yanıt:
`{"sonuc":"onaylandi|reddedildi|pin_istendi|tus|yanlis_pin|suresi_doldu|kilitli|gecersiz|kapandi","kalan_deneme":N,"hane":N}`.
`ozet_sha256` = `surum, id, baslik, metin, baglam, cihaz, seviye, olusturma, bitis` alanlarının sıralı anahtarlı, boşluksuz
JSON'unun SHA-256'sı.
