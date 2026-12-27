# GitHub'a yedek / çok cihaz

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

Vault **private** bir GitHub deposunda yedeklenir ve cihazlar kendiliğinden eşitlenir (S-61).
Üç adım:

```bash
gh auth login                                # (1) GitHub kimliği — ya da ortamda GITHUB_TOKEN
./bellek github kur                          # (2) private depo + ilk gönderim + otomatik senkron
./bellek github baglan <sahip>/bellek-vault  # (3) öteki cihaz: klonla
cd ~/bellek-vault && ./bellek setup          #     ve kur; onay depoyla geldi, otomatik senkron açık
```

`bellek github kur` ne yapar: depo yoksa **private** kurar, private olduğunu GitHub'dan **doğrular**
(public/bilinmeyen → reddeder), depo doluysa bu vault'la ortak geçmiş arar (ilgisizse reddeder: var olan
depoya yabancı geçmiş itilmez, klonla), uzağı `origin` yazar, `bellek gizlilik` taramasını çalıştırır
(sır varsa reddeder), ilk gönderimi yapar ve otomatik senkronu açar. Onayı insan verir; onay
`policy.json`dadır (ajan o dosyayı yazamaz, yalnız kapatabilir) ve depoyla birlikte gittiği için depoyu
klonlayan her cihaz otomatik senkronlanır.

**Tek onay yolu.** Kendi terminalinizden çalıştırırsanız soru orada sorulur. Ajan oturumundan aynı soru masaüstü
penceresi olarak, uzak onay kuruluysa (`bellek uzak-onay`) Telegram'dan gelir; iki kanal da yoksa komut durur ve kendi
terminalinizde çalıştırmanızı ister. Arka planda bekleyen bir şey kalmaz.

Otomatik senkron: her oturum başında ve tur sonunda (commit'ten sonra) ayrık ve sessiz bir
`bellek sync --otomatik` çalışır; en çok `senkron_min_aralik_sn` (300 sn = 5 dakika) aralıkla, üst üste binmeden.
Oturum sonu da bu tabanı atlamaz: aralık içindeki tetik kuyruğa girer, aralık dolunca çalışır; tetik kaybolmaz.
Her gönderimden önce deponun private olduğu yeniden doğrulanır (1 saat önbellek, S-115; doğrulanamıyorsa son
başarılı doğrulama 7 günden yeniyse gönderilir). Depo public çıkarsa gönderim durur, otomatik senkron
kapanır ve `bellek doctor` HATA verir. Doğrulama platformdan bağımsızdır (elle `bellek sync` dahil): GitHub'da
API, öteki sunucularda (GitLab, Gitea, kendi sunucun) ve API'ye ulaşılamadığında depo kimlik bilgisi olmadan okunmaya
çalışılır; okunabiliyorsa depo herkese açıktır ve gönderilmez. Denetimsiz olan yalnız yerel yol/`file://` uzağıdır. Otomatik senkron **varsayılan açıktır** (yeni kurulumda ve var olan kasalarda): `policy.json`da `senkron` kaydı yoksa açık sayılır; yalnız açık `senkron.otomatik=false` kapatır. Zorla göndermez: uzakla çakışma açık hatadır; kimlik yoksa ya da uzağa erişilemezse iş bozulmaz, hata `bellek sync durum` ve `bellek doctor`da görünür. Kapatmak: `./bellek sync otomatik --kapat` (onaysız; güvenli).

Kasa yalnız kendi deposuna gider (S-151). Depo ilk gönderimde sabitlenir; her gönderimden önce bellek, gönderimin gerçekten nereye gideceğini (`insteadOf` uygulanmış) git'e sorar ve sabit depo değilse soru sormadan, nedenini yazarak reddeder. Ortam değişkeniyle verilen git ayarları (`GIT_CONFIG_GLOBAL`, `HOME`, `XDG_CONFIG_HOME`, `GIT_SSH_COMMAND` gibi) kasa senkronuna uygulanmaz. Kasayı bilerek başka depoya taşımak için kendi terminalinde `./bellek sync hedef --sabitle` çalıştır; ajan oturumu, otonom mod dahil, bunu yapamaz. `./bellek sync hedef` sabit ve şimdiki hedefi gösterir.

```bash
bellek gizlilik                 # push ÖNCESİ kontrol: sır, mutlak ev yolu, e-posta
bellek gizlilik --path <dizin>  # aynı push öncesi kontrol herhangi bir git deposunda (vault gerekmez)
bellek sync                     # getir, birleştir, gönder (ajan/zamanlayıcı/servisten de, terminal gerekmez; yalnız fast-forward)
bellek github durum             # onay durumu + son senkron
```

`bellek gizlilik` HEAD ağacını ve erişilebilen git geçmişini tarar; sır bulursa çıkış kodu
sıfırdan farklıdır ve değeri yazmaz, yalnız `yol:satır (desen)` verir. Geçmişe bir kez girmiş
sır klonda ve uzak kopyada kalır: push etmeden önce temizlenmeli (terminalde `filter-repo`).
Depo **private** olmalı; `.index`, oturum durumu, kilitler ve `serve-token` git dışında kalır.
`bellek backup` şifresiz tar.gz üretir — bu arşivi buluta ya da depoya **yükleme**.

## Cihaz yedeği

GitHub kasayı taşır, yalnız cihazda duranları taşımaz. Kasa (S-132, S-134) bu parçaları kendi
içinde, `cihaz-yedek/` altında **düz dosya** olarak tutar: tek gizli uzak depo, `bellek-vault`, yedeğin tamamıdır ve
onu hangi cihaza klonlarsan her şey oraya gelir. Parola da ayrı depo da yoktur. Bu, içindeki belirteçlerin
(Telegram, LLM anahtarı, MCP girişleri) kasayı okuyabilen her kişi ya da oturum tarafından okunabileceği anlamına
gelir; kasa gizli kalmalıdır: `bellek sync` her gönderimden önce bunu doğrular ve herkese açık uzağa göndermez.

| Kasadaki dosya | Ne |
| --- | --- |
| `cihaz-yedek/<cihaz>/dosyalar/` | o cihazın parçaları, ev dizinine göre yollarıyla (`ev/…`), MCP bölümleri (`mcp/<ajan>.json`), bağlı projelerin gönderilmemiş işi (`proje/<ad>/…`) |
| `cihaz-yedek/<cihaz>/kipler.json` | dosya kipleri (git yalnız çalıştırma bitini tutar) |
| `cihaz-yedek/<cihaz>/icerik.json` | özet: öğe adları ve sayıları |
| `cihaz-yedek/<cihaz>/projeler.json` | proje klasörünün yalnız bilgi listesi: ad, yol, uzak (kimlik bilgisi ayıklanmış), dal, son commit |
| `cihaz-yedek/bagli-projeler.txt` | isteğe bağlı: gönderilmemiş işi tutulacak ek proje adları (satır başına bir) |

Tutulanlar: `~/.config/bellek` (cihaz kimliği, LLM anahtarı, gece ayarı), Telegram yönlendiricisinin ayarı,
belirteci, eşleşmesi ve kuyruğu, `~/.config/bellek-servis`, OpenCode MCP giriş dosyası, `~/.claude.json`,
`opencode.json` ve agy `mcp_config.json` içindeki MCP bölümleri, elle eklenen skill'ler (motorun kendi skill'leri
`setup` ile gelir), Telegram/ses/hata bildirimi servis birimleri ve kasaya bağlı projelerin (motorun kaynak klonu,
bir servis biriminin gösterdiği proje, `bagli-projeler.txt`'deki adlar) yalnız uzağında olmayanlar: gönderilmemiş
commit'ler git bundle olarak, commit edilmemiş değişiklik, küçük izlenmeyen dosyalar. Payı 16 MB'ı aşan bağlı proje
yalnız listede kalır. Dışarıda: vektör ve ses ortamları, konuşma modelleri, wayland-mcp ortamı (yeniden kurulur;
kaynakları listelenir), 2 MB'tan büyük dosyalar, `*.bak.*` kopyaları; toplamı 64 MB'ı aşan cihaz yedek almaz ve en
büyük parçalarını söyler.

Ayrı bir komut yoktur. `bellek sync` (elle ve otomatik) tanıtılmış her cihazda (`bellek cihaz tanit`) parçaları en
çok 30 dakikada bir toplar; yalnız baytları değişen dosya yeniden yazılır, kaybolan parça silinir
(`BELLEK_CIHAZ_YEDEK=0` kapatır). Sır taraması kasada yalnız `cihaz-yedek/`i atlar: kasanın geri kalanı ve başka her
depo eskisi gibi taranır, `bellek gizlilik` orada kaç nesneyi atladığını söyler.

Yeni cihazda kasayı klonla ve `./bellek setup` çalıştır. Cihazın henüz kimliği yoksa ve kasada tek cihazın parçaları
varsa setup onları yerine koyar; birden çok cihaz varsa `./bellek setup --cihazdan <id>` ile seçilir
(`--no-cihaz-parcalari` bu adımı atlar). Zaten kurulu cihazda setup parçaları kendiliğinden geri getirmez, böylece
sildiğin bir şey silinmiş kalır; `--cihazdan <id>` başka bir cihazın parçalarını alır ve cihaz kendi kimliğini korur.
Var olan farklı dosyanın üstüne hiç yazılmaz. MCP girişleri birleştirilir, eksik bağlı projeler klonlanır, servisler
geri konur ama etkinleştirilmez, kasadaki kopya yalnız sahibine açık (0600) yapılır. Misafir cihaz (`BELLEK_CIHAZ`
etiketi ya da kasadaki kaydı misafir diyen cihaz, ör. web oturumu) ne toplar ne de geri kurar.

## Birden çok cihaz, bir yönetici

Kasayı birden çok cihaz paylaşınca biri yönetici olabilir (S-128): gece LLM denetimi, bakım ve motor güncellemesi
o zaman yalnız orada çalışır.

1. Her cihazda: `./bellek cihaz tanit --ad <ad>` (`--surekli-acik` sürekli açık olanı işaretler).
2. Sürekli açık cihazda: `./bellek cihaz yonetici-ol` (kendi terminalinde senin onayınla).
3. İsteğe bağlı, herhangi bir cihazda: `./bellek cihaz mod dalli` (senin onayınla). Öbür cihazlar o zaman kendi
   `cihaz/<id>` dallarına gönderir, yönetici onları ana dala birleştirir.
4. Dallı modda, yöneticide: `./bellek sync --zamanlayici kur` birleştirme zamanlayıcısını kurar (yalnız kendi
   terminalinden). Her 10 dakikada birleştirir; `--aralik 5` 5 ile 60 dakika arasında başka bir aralık seçer, yeniden
   çalıştırmak aralığı değiştirir. `--zamanlayici durum` kurulu olup olmadığını ve aralığını gösterir,
   `--zamanlayici kaldir` kaldırır. Zamanlayıcı Linux'ta `systemd --user` birimi, macOS'ta LaunchAgent, Windows'ta
   Görev Zamanlayıcısı görevidir. Kurulmazsa yönetici yalnız kendi ajan oturumlarından biri senkron yaptığında
   birleştirir.

Başka bir cihazın `bellek is ver` ile bıraktığı işin cihaza ulaşması ve sonucun dönmesi de bu aralıkla olur. Bir cihaz
komut işini yalnız `bellek is izin` ile verdiğin ölçüde çalıştırır (varsayılan: kapalı).

Öbür cihaz komutları:

- `bellek cihaz` (`cihaz durum` ile aynı) bu cihazı, rolünü ve modu gösterir; `bellek cihaz liste` kayıtlı her
  cihazı motor sürümü ve son görülme zamanıyla listeler.
- `bellek cihaz ad <ad>` bu cihazın adını değiştirir; `bellek cihaz cikar <ad|kimlik>` (senin onayınla) bir cihazı
  çıkarılmış sayar, bıraktığı işler artık çalışmaz. Asıl kesme o cihazdaki GitHub belirtecini iptal etmektir.
- `bellek cihaz ozel ac|kapat` bu cihazın `private` ve kişisel kayıtları indeksleyip gösterip göstermeyeceğini
  belirler (`ac` senin onayını ister).
- `bellek task add --cihaz <ad>` tek bir cihaza görev, `bellek is ver <cihaz> --baslik "…" -- <komut>` komut işi
  bırakır.
- `bellek is` (`is liste` ile aynı) işleri ve bu cihazın iznini listeler, `bellek is goster <kimlik>` bir işi
  sonucu ve çıktısıyla gösterir, `bellek is calistir [<kimlik>]` bu cihazı bekleyen işleri çalıştırır.
- Not işi (komutsuz) `bellek is bitir <kimlik>` ile kapanır (başarısızsa `--hata`); `bellek is reddet <kimlik>` işi
  çalıştırmadan geri çevirir.
- Başka cihazdaki bir **ajana** iş vermek için bkz. [kutu.tr.md](kutu.tr.md) (`bellek kutu`).
