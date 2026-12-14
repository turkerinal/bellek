# Uzak onay: ekrandaki onayları Telegram'dan vermek (S-139, S-142)

Bellek bazı işler için modelin cevaplayamayacağı bir kanaldan onay ister: sudo bakım eylemleri (`bellek yetki
calistir`), GitHub yedeği ve otomatik senkron, cihaz rolleri ve Telegram düğmesiyle gelen `commit --onayla`
(politika, günlük, motor, şüpheli dosya). Bu onaylar bugüne kadar yalnız masaüstü penceresinden ya da etkileşimli
terminalden verilebiliyordu. Uzak onay açıkken bellek aynı soruyu Telegram'a **kendisi** gönderir:

- **Basit onaylar** (GitHub yedeği, otomatik senkron, Telegram'dan `commit --onayla`): mesajda isteğin özeti (ne,
  hangi komut/dosya, hangi cihaz, bitiş saati, özet kodu) ve ✅ Onayla / ❌ Reddet düğmeleri. Onayla yeter.
- **Tam yetkili onaylar** (root: `bellek yetki calistir`; cihaz rolleri): Onayla'dan sonra bellek aynı sohbete
  rastgele **4 haneli bir kod** gönderir. Aynı 4 haneyi yazıp gönderince onaylanır.

Masaüstü penceresi ya da terminal de varsa ikisi aynı anda sorar; **ilk gelen yanıt kazanır**, öteki kapanır ve
Telegram mesajı sonuçla düzenlenir. Ne masaüstü ne terminal varsa (kiralık uzak PC, yalnız Telegram) soru yalnız
Telegram'dan sorulur.

## Açma ve kapatma (kendi terminalinizde)

```
./bellek uzak-onay kur --sohbet <telegram-sohbet-kimliğiniz>
./bellek uzak-onay durum
./bellek uzak-onay kapat
./bellek uzak-onay bekleyenler   # yanıt bekleyen istekler
```

`--sohbet` verilmezse `kur` bilinen Telegram sohbetlerini (yönlendiricinin eşleştiği sohbet, mevcut ya da eski ayar)
numaralı listeler; numarayla seçersiniz (Enter ilkini alır, virgülle birden çok) ya da kimliği elle yazarsınız. Liste
yalnız öneridir, seçim sizindir. PIN sorulmaz. Bot belirtecini `kur` Telegram yönlendiricisinin kendi dosyasından
(`~/.config/telegram-yonlendirici/token`) alır; bulamazsa sizden ister (ekrana yazılmaz). Ardından root adımı için sudo
kendi hesap şifrenizi ister (bellek şifreyi görmez, saklamaz). 0.87–0.90 ile kurduysanız eski (PIN'li) ayar artık
okunmaz, `durum` bunu söyler ve uzak onay kapalı görünür: `kur`u bir kez yeniden çalıştırın. İsteğe bağlı
`--omur 60…1800` istek ömrünü saniye olarak ayarlar (varsayılan 600 = 10 dk). **Telegram yönlendiricisi 0.8.0 ya da
sonrası gerekir** (düğmeleri ve yazılan kodu bellek'e o iletir; eskisi yeni mesajları tanımaz). `kur` ve `kapat` ajan
oturumundan çalışmaz.

## Güvenlik özellikleri

- **Varsayılan kapalı.** Ayar dosyası (`/etc/bellek-uzak-onay.json`) yoksa hiçbir şey değişmez.
- **Güven kaynağı root'a ait (S-141).** Ayarın yeri sabittir; ortam değişkeni, `HOME` ya da `XDG_*` onu değiştiremez.
  Dosya ve dizini root'a ait, başkasınca yazılamaz ve düzenli dosya değilse, ya da süreç ayrı bir kullanıcı ad
  alanındaysa (`unshare -r`, ayrıcalıksız kapsayıcı) uzak onay kapalı sayılır. Dosya var ama güvenilmezse ya da
  ad alanı doğrulanamıyorsa Telegram'dan `commit --onayla` da reddedilir (tek düğmeli kanala düşülmez).
- **Onay anahtarı yalnız düğmede (S-142).** Her istek için iki rastgele anahtar (128 bit) üretilir ve yalnız Telegram
  düğmelerinin içinde durur; hiçbir dosyaya, sokete ya da denetime yazılmaz. Aynı kullanıcıyla çalışan ajan kuyruğu ve
  soketi görse de anahtarı bilmeden onay veremez. 4 haneli kod da tek başına geçmez: yalnız anahtarla birlikte.
- **Yalnız izinli sohbet.** Mesaj yalnız ayardaki sohbetlere gider, yanıt da yalnız onlardan kabul edilir; kod
  gönderildiği sohbetten yazılmalıdır.
- **Tek kullanımlık, kısa ömürlü, içeriğe bağlı.** Her istek rastgele 128 bitlik kimlik ve tam içeriğinin SHA-256
  özetini taşır; anahtar o isteğe özeldir, başka isteğe taşınamaz. İlk geçerli karar soketi kapatır ve dosyayı siler:
  yeniden oynatılamaz. Süresi dolan istek RET'tir. Bir kod yalnız o isteği onaylar.
- **Deneme sınırı.** İstek başına 3 yanlış kod isteği yakar (RET); kod en çok 3 kez gönderilir (yenisi eskisini
  geçersiz kılar). 15 dakikada toplam 5 hata (yanlış anahtar ya da kod) kanalı 15 dakika kilitler; kilitliyken doğru
  yanıt da geçmez.
- **Root yalnız o işlem için.** Kod onayı, katalogdaki o tek sabit eylemi (S-48 sudoers sarmalayıcısı) bir kez
  çalıştırır; genel root yetkisi verilmez, yeni bir yetki yolu eklenmez.
- **Ret kod istemez** (güvenli yön). Hiçbir istek kendiliğinden onaylanmaz; botun "tam yetki" kipi de bu akışa
  dokunmaz.
- **Denetim.** Açılış, gönderilemeyen mesaj, onay, ret, yanlış kod, kilit, süre dolumu ve ekrandan yanıt
  `~/.local/state/bellek/uzak-onay/denetim.jsonl`e, vault biliniyorsa denetim sayacına (`uzak_onay`) yazılır.
- Kabuk kapısı ayar dosyasını sır dosyası sayar (`sir_okuma`); kapının kipi değişmedi.

## GitHub yazımı Telegram onayıyla (S-143)

Kabuk kapısı ajanın GitHub'a yazmasını (`gh release create`, `gh repo delete`, yazan `gh api`…) engeller. Uzak onay
açıkken bu engel bir soruya dönüşür: kapının RET iletisi ajana aynı komutu
`./bellek github-yaz --neden "<neden>" -- <komut>` ile istemesini söyler. bellek komutun kendisini, hedef depoyu
(`git push`ta gönderilen her adın commit'iyle) ve ajanın gerekçesini Telegram'a (PC başındaysanız ekrana da; ilk gelen
kazanır) gönderir; onaylarsanız komutu **aynen, kabuksuz ve bir kez** çalıştırır.

| Seviye | Komutlar |
|---|---|
| ✅ Onayla yeter | olağan `git push` (dal, etiket, `--tags`), `gh release create/upload/edit`, `gh repo fork`, `gh workflow run` |
| Onayla + 4 haneli kod | zorla/silen/ayna `git push` (`-f`, `--force*`, `+ref`, `:ref`, `--delete`, `--mirror`, `--prune`), `gh release delete`, `gh repo create/edit/rename/archive/transfer/sync/delete`, `gh workflow enable/disable`, yazan her `gh api` |
| Hiç sorulmaz (yalnız siz) | `gh auth`, `secret`, `variable`, `ssh-key`, `gpg-key`, `gist`, `codespace`, `alias`, `extension`; tanınmayan her şey |

- Uzak onay **kapalıyken** hiçbir şey değişmez: ajan komutu size verir, kendi terminalinizde çalıştırırsınız.
- Uzak onay açıkken ajanın kabuğundan GitHub uzağına zorla/silen `git push` da RET'tir ve aynı yola (kod ile) yönlenir.
  Olağan `git push` ve GitHub dışı uzaklar eskisi gibidir.
- Yalnız `gh` ve `git push` çalışır; git'in genel seçenekleri (`-c`, `-C`, `--git-dir`) ve `--receive-pack`/`--exec`
  reddedilir. Vault deposu bu yoldan gönderilmez (vault `bellek senkron` ile gider).
- Komut bir sır dosyasını (`~/.ssh/…`, `.env`, `*.pem`…) ya da vault içindeki bir yolu içeriyorsa sorulmadan reddedilir;
  `git push`ta gönderim kapısının gizlilik taraması aynen uygulanır.
- Onay tek kullanımlıktır ve gösterilen komuta bağlıdır; her onay ve ret denetime (`github_yaz`) yazılır.
- Kalan risk: onayladığınız komutun etkisi gerçektir (ör. açık depoya sürüm). Mesajdaki komutu okuyun; emin değilseniz
  ❌ Reddet.

## Tehdit modeli

Korunan: ajanın (ya da istem enjeksiyonuyla yönlendirilen bir modelin) kendi isteğini kendisi onaylaması; başka bir
isteğin onayının bu isteğe taşınması; eski bir onayın yeniden kullanılması; izinli olmayan bir sohbetten onay.

Kalan riskler (dürüstçe):
- **Kod bildiğiniz bir sır değildir.** Aynı sohbete gönderilip oraya yazıldığı için yalnız o Telegram sohbetine
  erişimi kanıtlar. Kilidi açık telefonunuzu ya da Telegram oturumunuzu ele geçiren biri root onayları dahil her
  şeyi onaylayabilir. 0.87–0.90'daki PIN buna karşı korurdu; S-142 bunu kullanıcı isteğiyle bıraktı. Telegram'da iki
  adımlı doğrulamayı ve telefon kilidini açık tutun.
- **Bot belirteci** artık `/etc/bellek-uzak-onay.json`da da durur (dosya 0640, grubunuz okur). Yönlendiricinin kendi
  belirteç dosyası zaten aynı kullanıcıya okunurdur. Belirteci ele geçiren, düğmeli mesajları göremez ama bot adına
  mesaj gönderebilir; onay vermek için düğmedeki anahtarı bilmesi gerekir. Belirteci sır gibi saklayın.
- Aynı kullanıcı olarak **keyfi kod çalıştırabilen** bir süreç motorun değiştirilmiş bir kopyasını çalıştırabilir ya
  da belirteçle botun güncellemelerini okumaya çalışabilir (yönlendiriciyle yarışarak). Bu, masaüstü penceresine
  otomasyonla tıklayabilmesine denktir; savunma kabuk kapısıdır.
- Çok kullanıcılı bir makinede hesaplar ortak birincil grup kullanıyorsa (ör. `users`), o gruptaki öteki kullanıcılar
  ayar dosyasını (belirteç dahil) okuyabilir. Böyle bir makinede hesabınıza özel birincil grup kullanın.
- Ajan sokete yanlış yanıt yollayarak kanalı kilitleyebilir: bu yalnız hizmet engellemedir, onay vermez; masaüstü ve
  terminal yolu çalışmaya devam eder.
- Kiralık bir uzak PC'nin sahibi (root) her şeyi görebilir; bu kanal ona karşı koruma sağlamaz.

## Protokol v2 (motor ↔ yönlendirici)

Kuyruk: hesabın ev dizininde `~/.local/state/bellek/uzak-onay/` (0700; ortam değişkeniyle taşınamaz). İstek dosyası
`istek-<id>.json`: `surum, id, baslik, metin, baglam, cihaz, seviye, olusturma, bitis, bitis_ts, ozet_sha256, soket`;
sır içermez. Soket dinlemeye başladıktan sonra yazılır, karar ya da süre sonunda silinir. Motor mesajı Bot API ile
kendisi gönderir (`sendMessage`, sonuçta `editMessageText`; `getUpdates` çağırmaz). Düğmelerin `callback_data`sı
`uo2|<id>|e|<anahtar>` ve `uo2|<id>|h|<anahtar>` (anahtar 22 karakter, `[A-Za-z0-9_-]`). Yönlendirici düğmeye basılınca
sokete tek satır JSON yollar: `{"surum":2,"id","karar":"evet"|"hayir","anahtar","sohbet":<int>}`; kod yazılınca
`{"surum":2,"id","karar":"kod","anahtar","kod":"NNNN","sohbet":<int>}`. Yanıt:
`{"sonuc":"onaylandi|reddedildi|kod_gonderildi|yanlis_kod|suresi_doldu|kilitli|gecersiz|kapandi","kalan_deneme":N}`.
`ozet_sha256` = `surum, id, baslik, metin, baglam, cihaz, seviye, olusturma, bitis` alanlarının sıralı anahtarlı,
boşluksuz JSON'unun SHA-256'sı.
