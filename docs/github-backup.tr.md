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

**Bilgisayardan uzaktaysanız onay kaybolmaz.** Ajan oturumunda masaüstü penceresi varsa (ya da `--bekle`
verirseniz) onay penceresi ayrı bir süreçte **süresiz** açılır; komut hemen döner, siz dönüp
"Onayla"ya basınca kurulum kendiliğinden yapılır. Bir seferde tek pencere açılır; sonucu
`bellek github durum` (ya da `bellek senkron durum`) gösterir: bekliyor / tamam / reddedildi / hata.
Kendi terminalinizden `./bellek github kur` çalıştırırsanız anında onaylarsınız.

Otomatik senkron: her oturum başında ve tur sonunda (commit'ten sonra) ayrık ve sessiz bir
`bellek sync --otomatik` çalışır; en çok `senkron_min_aralik_sn` (120 sn) aralıkla, üst üste binmeden.
Her gönderimden önce deponun private olduğu yeniden doğrulanır (1 saat önbellek, S-115; doğrulanamıyorsa son
başarılı doğrulama 7 günden yeniyse gönderilir). Depo public çıkarsa gönderim durur, otomatik senkron
kapanır ve `bellek doctor` HATA verir. Doğrulama platformdan bağımsızdır (elle `bellek sync` dahil): GitHub'da
API, öteki sunucularda (GitLab, Gitea, kendi sunucun) ve API'ye ulaşılamadığında depo kimlik bilgisi olmadan okunmaya
çalışılır; okunabiliyorsa depo herkese açıktır ve gönderilmez. Denetimsiz olan yalnız yerel yol/`file://` uzağıdır. Kapatmak: `./bellek senkron otomatik --kapat` (onaysız; güvenli).

```bash
bellek gizlilik                 # push ÖNCESİ kontrol: sır, mutlak ev yolu, e-posta
bellek gizlilik --path <dizin>  # aynı push öncesi kontrol herhangi bir git deposunda (vault gerekmez)
bellek sync                     # elle: getir, birleştir, gönder (push yalnız terminalden)
bellek github durum             # onay durumu + son senkron
```

`bellek gizlilik` HEAD ağacını ve erişilebilen git geçmişini tarar; sır bulursa çıkış kodu
sıfırdan farklıdır ve değeri yazmaz, yalnız `yol:satır (desen)` verir. Geçmişe bir kez girmiş
sır klonda ve uzak kopyada kalır: push etmeden önce temizlenmeli (terminalde `filter-repo`).
Depo **private** olmalı; `.index`, oturum durumu, kilitler ve `serve-token` git dışında kalır.
`bellek backup` şifresiz tar.gz üretir — bu arşivi buluta ya da depoya **yükleme**.
