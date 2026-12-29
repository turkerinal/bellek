# Otomasyon: gece denetimi, zamanlanmış görevler ve uzun işler

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

## Gece LLM denetimi (`bellek gece`)

`bellek setup` ile varsayılan olarak açılır (atlamak: `--no-gece`, yönetmek: `./bellek gece kur|durum|kaldir|bakim`):

- **Varsayılan olarak anahtarsız:** giriş yapılmış **OpenCode** veya **Claude Code** oturumunu otomatik algılar (ikisi
  de girişliyse `opencode → claude` yedek zinciri kurulur; `agy` kullanılmaz; zorlamak için
  `--cli opencode|claude [--model <model>]`). Özel OpenAI uyumlu uç nokta alternatif olarak sürer:
  `./bellek gece kur --base <URL> [--model <model>] --key-env <ENV>|--key-file <YOL>|--provider <hesap>`.
- **Yedek zincir ve özet modeli:** `--zincir "opencode:hesap1/model, opencode:hesap2/model, claude:sonnet"` kurulumda
  her halkayı sınar ve hata/zaman aşımı/geçersiz yanıtta sıradakine geçer.
  `./bellek gece ozet-model claude:claude-haiku-5-5` yalnız birleşik kart kuralları için ayrı, hızlı model atar (`-`
  sıfırlar).
- **Zamanlama, kapsam ve sınırlar:** `03:30`'da çalışır (Linux `systemd --user` + 12 saat sonra `bellek-bakim.timer`,
  Windows Görev Zamanlayıcısı kullanıcı oturumu açıkken, macOS launchd — yalnız birim testleriyle sınandı; kurulamazsa
  elle yönerge), ayarlar `~/.config/bellek/` altında `0600` izinle durur, kancalar susturulur (`BELLEK_KANCA=0`).
  Bayat dosya-kaynak alıntılarını (birebir kontrol + ikinci çağrı onayı) ve bayat `Durum (tarih):` pinned paragraflarını güvenle onarır. `--private` kayıtlar hiç gönderilmez; işlemler geri
  alınabilir (`restore`), hatalar sonraki oturum kartında ve `gece durum`'da görünür (`--tazele` şimdi ölçer;
  `./bellek gece bakim --kapat` 12 saatlik bakım zamanlayıcısını kaldırır).
- **Çağrı tavanı:** koşu başına en çok 10000 çağrı; CLI girişinde de kendi uç noktanızda da aynıdır, hiçbir durumda
  artmaz. Koşu pratikte daha erken biter: incelenecek kayıt kalmayınca, 10 saat dolunca ya da art arda 5 çağrı başarısız
  olunca (kota bitti, giriş düştü). Linux'ta günde en çok iki koşu olur. Kotanızı korumak için `~/.config/bellek/gece.env`
  dosyasına `BELLEK_LLM_MAX_CALLS=100` gibi bir satır ekleyin; sonraki koşu bunu okur, `gece kur` satırı korur.

## Zamanlanmış görevler (`bellek zamanla`)

Bir ajan istemini zamanında (Linux `systemd --user`, Windows Görev Zamanlayıcısı, macOS `launchd`) kasada başsız
çalıştırır. OpenChamber'ın açık olması gerekmez. Siz genişletmedikçe salt okunurdur. İş listesi cihazda durur
(`~/.config/bellek/zamanla.json`), kasaya girmez.

```bash
./bellek zamanla ekle sabah-ozet --istem "Dünkü kayıtları ve açık görevleri özetle" --saat 08:30 --ajan claude
./bellek zamanla ekle haftalik --istem "Açık görevleri gözden geçir" --gun pzt,per --saat 09:10 --zincir claude:haiku
./bellek zamanla ekle haber --web --site example.com --istem "Yeni duyuruları listele" --her 120 --bildirim sonuc
./bellek zamanla liste              # sonraki koşu, son sonuç, arızalar
./bellek zamanla dene sabah-ozet    # şimdi çalıştır
./bellek zamanla duraklat sabah-ozet
./bellek zamanla surdur sabah-ozet
./bellek zamanla sil sabah-ozet
```

- **Ne zaman:** `--saat` her gün; `--gun` ile seçilen günlerde, `--tarih` ile bir kez. `--her N`, gece yarısından
  sayarak N dakikada bir (15-1440). `ekle` var olan bir adla çağrılırsa bütün tanımı değiştirir.
- **Onay:** `--yaz`, `--web` ve `--on-betik` işini ajan oturumu eklerken, değiştirirken ve sürdürürken onayınız gerekir.
  Oturumlu ya da `form`/`tam` yetkili `--web` işinde otonom mod sizin yerinize yanıt vermez. Onay gerektiren her iş
  (`--yaz`, `--on-betik` ve bütün `--web` işleri) yalnız onayladığınız hâliyle çalışır: kayıtlı tanımı elle
  değiştirildiyse, salt okunur bir iş onaysız genişletildiyse ya da henüz onay izi yoksa durur ve `zamanla surdur AD`
  ister. `ekle` sırasında onay izi yazılamazsa zamanlayıcı kurulu kalmaz.
- **İşe göre model:** `--kademe hafif|orta|guclu`, `--ajan`, `--model` ve `--zincir` yerine geçer: model her koşuda
  [`bellek model`](models.tr.md) tablonuzdan okunur. Var olan iş için: `bellek zamanla kademe AD --kademe hafif`.
- **Yedek:** ajanın kotası dolduysa, girişi düştüyse ya da hata veriyorsa `--zincir`deki modeller sırayla denenir. Bir şeyi
  değiştirmiş olabilecek iş başka modelle yinelenmez; size bildirilir.
- **Kaçan koşu:** bilgisayar kapalıysa ortak nöbet (`zamanla yokla`, zamanlayıcı çağırır) işi bir kez çalıştırır, kaçan her
  saat için ayrı ayrı değil. 24 saatten eski tek seferlik iş çalıştırılmaz, bildirilir.
- **Tek koşu:** aynı iş aynı anda iki kez çalışmaz. Yarıda kesilen koşu bildirilir, yinelenmez.
- **Sonuç:** bulgu kasaya yazılır. Bildirecek bir şey yoksa ajan `BULGU YOK` yazar; kayıt da bildirim de olmaz.
  `--web` bulgusu dış sayfa metnidir: oturum kartına ve her mesajdan önceki otomatik aramaya girmez, `bellek recall`
  ile bulunur. Gösterilirken açılan siteler ve bunun kullanıcının sözü ya da kararı olmadığı yazılır.
  Arıza her zaman bildirilir; `--bildirim sonuc` bulguyu da gönderir. `BELLEK_ZAMANLA_BILDIRIM=0` bildirimleri kapatır.
- **Ön betik:** `--on-betik` önce bir komut çalıştırır (kabuksuz). Çıkış 0 çıktısını modele veri olarak verir, 75 "iş yok"
  demektir ve model açılmaz, diğerleri hatadır. Betik dosyası sonradan değişirse yeniden onay istenmez.
  `--web` işinde bu çıktı izin vermez: yalnız orada geçen e-posta ya da dış adres sayfaya yazılmaz.
- Eski sürümle eklenen salt okunur (`--on-betik`siz) işler olduğu gibi çalışır; onay izi olmayan eski `--yaz`,
  `--on-betik` veya `--web` işleri durur ve bir kez `zamanla surdur AD` ile onay ister (aynı komut zamanlayıcıyı da
  yeniler).
- `--web` seçenek kuralları (`--site`, `--sayfa` 1-100, `--sure` 30-3600 ve `_` içeren `--oturum` adları) `bellek web`
  ile ortaktır.
- `BELLEK_GECE_ZAMANLAYICI=0` bellek'in bütün zamanlayıcıları yazmasını kapatır, bunlar dahil.

## Web görevleri (`bellek web`)

Aracı olmayan bir model (kabuk, dosya, ağ yok), bellek'in ayrı bir tarayıcıda açtığı sayfaları okur. Model yalnız adım
isteyebilir; bellek isteği kodda denetleyip kendisi yapar. Yalnız Linux; `agent-browser` ile Firefox ya da Chromium
gerekir. Ajan claude ya da opencode olabilir.

Tarayıcı kısmı isteğe bağlı bir ek pakettir. O olmadan bellek'in geri kalanı ve öteki zamanlanmış görevler aynen çalışır.

```bash
./bellek extra kur tarayici
./bellek web surucu ac       # onayınızı ister, sonra tarayıcı sürücüsünü açar
./bellek web --durum
./bellek web "Son sürüm hangisi?" --site example.com
./bellek web oturum ac isim --site example.com    # görünür pencerede girişi siz yaparsınız
./bellek web "Yeni ileti var mı?" --site example.com --oturum isim --goster
./bellek web izle                                 # çalışan web işlerini salt okunur yerelde izle
./bellek web izle --acma                          # tek kullanımlık adresi yazdır, tarayıcıyı açma
./bellek web izle --json                          # çalışan web koşularını JSON listele
./bellek web oturum liste
./bellek web oturum sil isim
```

| `--yetki` | Okuma, bağlantı izleme | Sıradan form doldurma ve gönderme | Satın alma, silme, yayınlama, gönderme, belirsiz düğme |
|---|---|---|---|
| `oku` (varsayılan) | evet | listelenir, yapılmaz | listelenir, yapılmaz |
| `form` | evet | evet | listelenir, yapılmaz |
| `tam` | evet | evet | her seferinde, yalnız o adım için size sorar |

Formu kendiliğinden gönderen seçim kutusu ya da alan, belirsiz düğme sayılır. Sıradan düğmelerde ("Devam", "İleri",
"Uygula") risk araması form dışındaki yakın bağlamı (`h2`/`h3`, üst kapsayıcı metni) ve üst öğelerdeki `onclick`
özniteliklerini de denetler; betikle eklenen `addEventListener` dinleyicileri HTML'den görülemez. Onay sorusunda formun
gideceği yer, dolu alanlar ve işaretli kutular görünür; metin kısaltılmaz ve uzak kanala (Telegram) sığmayacak kadar
uzunsa işlem yapılmaz, nedeniyle birlikte bekleyenler listesine yazılır (bilgisayarda çalıştırabilirsiniz).

- **Sürücü yalnız onayladığınız hâliyle çalışır.** bellek onu kasada korunan bir klasöre kopyalar ve her başlangıçta
  denetler. Paket kendiliğinden ya da sizin isteğinizle güncellenirse, yenisini `web surucu ac` ile onaylayana kadar eski
  sürücü çalışır (yeni sürücü doğrulamadan geçemezse eski dosyalar ve kayıt aynen korunur). `./bellek web surucu kapat`
  kapatır. Saklanan oturumları önce silin; yoksa dururlar.
- **Hiçbir yetkide yapılmaz:** parola, doğrulama kodu ya da kart bilgisi yazma (`contenteditable` alanlar dahil), dosya
  yükleme, verdiğiniz `--site` listesinin dışına çıkma.
- **`--site` yazmazsanız** banka, yatırım ve ödeme siteleri dışında genel web siteleri açılır. Yerel ağ ve doğrudan IP
  adresleri kapalıdır. `--site` ile açılmış bir oturum kendi sınırını korur. Yanıltıcı bir sayfa, modeli başka bir
  sitede okuduğu bilgiyi arama kutusuna yazmaya ikna edebilir. Hassas hesaplarda `--site` ile erişimi sınırlayın.
- **Hafıza:** Görevle eşleşen, sizin belirttiğiniz en fazla altı tercih ve kural model sağlayıcısına gönderilir.
  Özel kayıtlar ve ajan notları eklenmez. Bu kayıtlar ek yetki vermez.
- **Sayfa eksik görünüyorsa ya da giriş tamamlanmıyorsa** site büyük olasılıkla başka bir alan adı da kullanıyordur
  (görseller, ortak giriş). Onu `--site`a ekleyin; `oturum ac`, `bellek web` ve zamanlanmış web görev raporları
  engellenen yan alan adlarını listeler.
- **Henüz yapılamaz:** sitenin kendi "emin misiniz?" kutusunu açtığı adımlar ve gömülü çerçevelerin içi.
- **Canlı izleme:** `./bellek web izle [ad|koşu]` yalnız `127.0.0.1` üzerinde, tek kullanımlık adresli, salt okunur bir
  yerel sayfa açar; süren tek seferlik ya da zamanlanmış işe sonradan bağlanabilir ya da başlamasını bekleyebilirsiniz.
  Görüntü yalnız izleyen varken akar (sayfa kapanınca 5 sn içinde durur) ve Linux ağ kafesi yoksa güvenlik nedeniyle
  açılmaz (yalnız adımlar görünür). Görev metni, oturum adı, yazılan metin ve form değerleri sayfaya girmez. Tek
  seferlik iş için `--goster` görünür penceresi de durur.
- **Oturumlar** bu bilgisayarda `~/.local/share/bellek/tarayici/` altında, kendi tarayıcınızdan ve kasadan ayrı durur.
  Girişte "beni hatırla"yı seçin, bitince pencereyi kapatın. bellek yazdıklarınızı okumaz.
- **Oturum açıkken hesabınızdaki sayfaların metni model sağlayıcısına gider.**
- **Banka, yatırım ve ödeme siteleri** kapalıdır. `--finans` böyle bir siteyi her seferinde onayınızla ve salt okunur
  açar; zamanlanmış görevde kullanılamaz. Liste eksiktir: tanımadığı siteyi sıradan site sayar.
- Oturum, `form`, `tam` ve `--finans` onayınızı ister; otonom mod sizin yerinize yanıt vermez.

## Uzun işleri sürdürme (OpenCode 2)

Uzun bir işi normal bir cümleyle verin. Ajan `bellek_step` aracıyla hedefi, doğruladığı ilerlemeyi ve sıradaki adımı
yerel oturum durumunda saklayabilir; sıkıştırmada ve aynı sohbette "devam et" yazınca geri gelir, "dur" veya "iptal et"
temizler. Ajan son araç çağrısında devam isterse başarılı turun ardından aynı sohbet otomatik sürer — her kullanıcı
mesajı için en fazla **3 ek tur** (model kotası kullanır). Aynı ilerleme metni, kesinti, hata veya araya giren başka bir
araç devamı iptal eder; ajanın bunu istemesi ve hostun açık kalması gerekir. `BELLEK_STEP=0` aracı kapatır.

## Paralel worktree (`bellek devret --worktree`)

`./bellek devret --mode yaz --worktree --cwd PROJE --to claude,agy --pay "claude=uygulama" --pay "agy=testler" "ortak görev"`
ajanları `bellek projects dir` altındaki temiz, güvendiğiniz bir Git kökünde ayrı dal ve worktree'lerde çalıştırır
(`--mode yaz --devam dv-…` ile sürdürülür). İnceleme, birleştirme ve temizlik size aittir.

## Başsız ajanların soruları (`bellek soru`)

Soru aracı olmayan ajan (`devret`, `kutu` ya da bir sohbet köprüsü) kararınız gerekince yanıtını bir `bellek-soru`
bloğuyla bitirir. `./bellek soru yonerge` bu biçimi yazar; `./bellek soru ayikla` yanıtı stdin'den okuyup metni ve
soruları JSON verir. `devret` işi `soru_bekliyor` olarak listeler; `--devam` komutuyla yanıtlarsınız. `kutu` işi soruları
işi veren cihaza döndürür ve hiçbir şeyi birleştirmez. Yalnız siz yanıtlarsınız; bir arayüz gerekmez.

İlgili: [taze bağlamda değişiklik incelemesi](review.tr.md) ve [geliştirme modu](development-mode.tr.md).
