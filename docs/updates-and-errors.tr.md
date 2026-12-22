# Güncelleme ve hata bildirimi

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

## Kendiliğinden güncelleme

bellek kendini günceller. Proje sahibinin imzaladığı yeni bir sürüm etiketi (`vX.Y.Z`) yayımlanınca arka plandaki
bir süreç onu **sormadan** kurar.
Ajan bunu bir gün boyunca her sohbette bir kez, kapatma komutuyla birlikte tek satırda söyler.

- **Ne çalışır:** `./bellek update uygula` ile aynı adımlar: `git fetch --tags`, klonu en yüksek `vX.Y.Z` etiketine ilerletme
  (dalın ucuna asla: `git merge --ff-only <etiket>`), vault'ta `./bellek update` (duman testi başarısızsa geri alır),
  ardından yeni motorla `./bellek doctor`.
- **İmza:** sürüm imzası, bilgisayarınızda kurulu motorun içindeki açık anahtarla denetlenir; indirilen sürümdeki anahtara
  bakılmaz. Git, gpg ve ssh ayarlarınız kullanılmaz; `ssh-keygen` bulunmalıdır. Anahtar taşımayan motor hiçbir sürümü
  kendiliğinden kurmaz.
- **Elle güncelleme daha esnektir:** `./bellek update uygula` siz onaylayınca imzasız etiketi de kurar ve bunu bildirir. Orada
  da reddetmek için `BELLEK_GUNCELLEME_IMZA_ZORUNLU=1` verin. Git ile imzalanmış etiket `git verify-tag` geçmelidir.
- **Ne zaman kurmaz:** klonda kaydedilmemiş değişiklik varsa, klon `main`/`master` dışında bir daldaysa, etikete ileri
  sarılamıyorsa ya da etiketler çekilemiyorsa. Klon olduğu gibi kalır. Başarısız olan sürüm, daha yenisi çıkana dek yeniden
  denenmez. İmzasız ya da imzası doğrulanamayan sürüm de kendiliğinden kurulmaz.
- **Kuramazsa** ajan bunu her yeni sohbette yanıtının ilk satırında söyler ve elle denemeyi önerir; onay verirseniz
  `./bellek update uygula` çalıştırıp çıktıyı gösterir. Bir adım başarısız olursa sonrakiler koşmaz, hiçbir şey sıfırlanmaz.
- **Elle:** `cd <bellek klonu> && git fetch --tags && git merge --ff-only <vX.Y.Z> && cd <vault> && ./bellek update` (`--check` ile önce bakabilirsiniz).
- **Ağ davranışı:** en çok 6 saatte bir, ayrık bir süreçte `git ls-remote --tags` (yalnız genel depodaki etiket adları);
  yeni sürüm yalnız varsa indirilir.
  Kancalar ağa çıkmaz. Vault içeriği, yol ya da kullanıcı bilgisi gönderilmez; kimlik bilgisi kullanılmaz.
- **Kapatmak** (kontrolü ve kendiliğinden güncellemeyi birlikte): `bellek update kapat` (ya da ortam değişkeni `BELLEK_GUNCELLEME=0`); açmak `bellek update ac`;
  durum `bellek update durum`. Ayar cihaza/kullanıcıya özeldir (`~/.config/bellek/guncelleme.json`), vault'a yazılmaz.
- **Fork/kendi depon:** `bellek update ac --depo https://sunucu/sahip/depo` (yalnız düz https adresi).

### `0.126.2` öncesi klonlar için tek seferlik kayıpsız geçiş

2026-12-20'de `main` dalındaki otomatik bot yazar/ortak-yazar kayıtları temizlendi, `v0.126.1` etiketi ise taşınmadan
korundu. Yeni klonlar `v0.126.2` ve sonraki etiketlere kendiliğinden ileri sarar. Eski `main` geçmişinden açılmış
klonlar tasarımları gereği otomatik zorla sıfırlama yapmaz (`bellek update uygula` ayrışmış klonda durur).
Klonunuz temizse (`git status --porcelain` boşsa), yerel yedek dal bırakarak tek seferlik geçebilirsiniz:

```bash
cd ~/bellek-projects/bellek
git branch yedek-eski-main
git fetch origin main --tags
git checkout -B main v0.126.2
cd ~/bellek-vault && ./bellek update && ./bellek doctor
```

Yerel commit'iniz ya da kaydedilmemiş düzenlemeniz varsa önce kendi dalınızda koruyup inceledikten sonra aktarın.

### Sürüm imza anahtarı (proje sahibi)

- **Bir kez oluşturun,** kendi terminalinizde ve parolayla: `ssh-keygen -t ed25519 -C bellek-surum -f ~/.ssh/bellek-surum`.
  `~/.ssh/bellek-surum.pub` içindeki tek satırı `bellek/imza_anahtarlari` dosyasına ekleyip commit edin. `.pub` olmayan dosyayı kimseyle paylaşmayın.
- **Her sürümü imzalayın,** sürüm commit'inde: `python3 scripts/surum_imzala.py --anahtar ~/.ssh/bellek-surum`. Etiketi oluşturur,
  göndermez. `git tag -s` kullanmayın: S-183 öncesi motorlar onu doğrulayamaz ve bir daha güncellenemez.
- **Anahtarı değiştirmek:** eski anahtarla imzalı, `bellek/imza_anahtarlari` içinde iki anahtarı da taşıyan bir sürüm yayımlayın.
  Sonrakileri yeni anahtarla imzalayıp eskisini çıkarın. O sürümü atlayan kişi bir kez elle günceller.
- **Anahtar sızarsa ya da kaybolursa** onu çıkaran, yeni anahtarı taşıyan bir sürüm yayımlayın. Yalnız eski anahtara güvenen
  bilgisayarlar bunu kendiliğinden kurmaz; her kullanıcı bir kez elle günceller. O zamana dek sızan anahtar onlarda geçerlidir.

## Hata bildirimi (`bellek hata`)

bellek'in kendi kodunda beklenmeyen bir hata olursa ajan bunu sana söyler, önce kendisi çözmeyi dener; bellek'teki bir
hataysa sana kişisel bilgi taşımayan bir GitHub issue taslağı gösterir. Hata yokken bağlama hiçbir şey eklenmez.

- Hata `.index/hatalar.json`a yazılır (yerel, git'e ve yedeğe girmez). Aynı hata tek kimlikte toplanır (`H-xxxxxxxx`).
- Ajan notu yalnız yeni hatada, bir kez gelir. Nedeni yereldeyse (bozuk dosya, izin, eksik bağımlılık) ajan giderir ve
  `bellek hata cozuldu <id>` der.
- `bellek doctor`daki başarısız vault commit'i ve fail-open uyarıları düzelince kanıtla kapatılır:
  `bellek hata cozuldu git_fail --kanit "<ölçüm>"` (ya da `failopen:<yer>`). Gece arızası, sonraki tam gece turu
  hatasız bitince kendiliğinden kapanır. Geçmiş silinmez; yeni olay uyarıyı yeniden açar.
- `bellek hata` listeler, `bellek hata goster <id>` gönderilecek metni olduğu gibi gösterir, `bellek hata bildir <id>`
  taslak ile önceden doldurulmuş issue bağlantısını basar. **Issue'yu sen açarsın:** bağlantıya tıklayıp gönderirsin;
  bellek issue açmaz, GitHub belirteci kullanmaz. Aynı hata zaten bildirilmişse onun bağlantısını verir (anonim arama,
  yalnız hata kimliği gider; `--cevrimdisi` kapatır).
- Taslakta yollar, kullanıcı/makine adı, e-posta, anahtar ve not içeriği olabilecek uzun metin yoktur; iz yalnız
  bellek'in kendi dosya/satır/işlev adlarıdır. Göndermeden önce yine de göz at.
- Kendi çatalını dağıtıyorsan: `BELLEK_HATA_DEPO=sahip/depo`.

## Sürüm öncesi temiz HOME kurulum sınaması

Yeni sürüm etiketlemeden önce `INSTALL.md` akışının tamamı yalıtılmış geçici bir `HOME` üzerinde (ağsız: yerel depodan klon, `bin/bellek setup`, `doctor`, tüm host dosyaları, `~/.config/bellek/config.json`, simüle Claude Code turu ve ikinci `setup` eşgüçlülüğü) elle sınanabilir:

```bash
python3 scripts/kurulum_sinama.py                  # adım adım PASS/FAIL (çıkışta geçici dizini siler; incelemek için --keep)
python3 -m unittest tests/test_kurulum_uctan_uca.py -v
```

## Halka açık anlık görüntü için yayın öncesi gizlilik kapısı

Halka açık depo bir sürüm etiketinin anlık görüntüsünü alır. Yayından önce o etiket taranır (S-115):

```bash
python3 scripts/yayin_gizlilik.py --ref vX.Y.Z      # çıkış 0 = temiz; 1 = bulgu (yayımlama); 2 = yasak listesi yok
```

Yerleşik kurallar gerçek ev dizini yollarını ve e-posta adreslerini yakalar (yer tutucular, örnek alan adları ve GitHub
noreply serbesttir). Kişisel terimler (ad, hesap, sağlayıcı, hitap) **depoya hiç girmeyen** bir yasak listesine yazılır:
`~/.config/bellek/yayin-yasak.txt` (ya da `BELLEK_YAYIN_YASAK`), satır başına bir büyük/küçük harf duyarsız düzenli ifade.
