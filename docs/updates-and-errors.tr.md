# Güncelleme ve hata bildirimi

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

## Güncelleme ve yeni sürüm bildirimi

Yeni bir sürüm yayınlandığında ajan bunu, sen güncelleyene dek her yeni sohbette bir kez, **yanıtının ilk satırında**
söyler (bildirim ilk turun bağlamının başında ve ÖNEMLİ işaretiyle gelir; karttan kesilmez, sona not diye eklenmez);
güncelse bağlama hiçbir şey eklenmez. Bildirim sürüm etiketlerine (`vX.Y.Z`) dayanır.

- **İsteğinden önce önerir, onaysız kurmaz.** Yeni sürüm varsa ajan isteğini yerine getirmeden önce güncellemeyi önerir
  ve ısrar eder. Onay verirsen `./bellek guncelleme uygula` çalıştırır: klonda `git fetch --tags`, en yüksek `vX.Y.Z` etiketine ilerletme (dalın ucuna asla: `git merge --ff-only <etiket>`; imzalı etiket `git verify-tag` geçmeli, imzasız etiket öyle bildirilir, `BELLEK_GUNCELLEME_IMZA_ZORUNLU=1` imzasızı reddeder; fark özeti yazdırılır), vault'ta
  `./bellek update` (duman testi başarısızsa geri alır), ardından yeni motorla `./bellek doctor`; sonra isteğine döner.
  Bir adım başarısız olursa sonrakiler koşmaz, hiçbir şey sıfırlanmaz; ajan çıktıyı sana gösterir. Elle yapmak istersen:
  `cd <bellek klonu> && git fetch --tags && git merge --ff-only <vX.Y.Z> && cd <vault> && ./bellek update` (`--check` ile önce bakabilirsin).
- **Ağ davranışı:** en çok 6 saatte bir, ayrık bir süreçte `git ls-remote --tags` (yalnız genel depodaki etiket adları).
  Kancalar ağa çıkmaz. Vault içeriği, yol ya da kullanıcı bilgisi gönderilmez; kimlik bilgisi kullanılmaz.
- **Kapatmak:** `bellek guncelleme kapat` (ya da ortam değişkeni `BELLEK_GUNCELLEME=0`); açmak `bellek guncelleme ac`;
  durum `bellek guncelleme durum`. Ayar cihaza/kullanıcıya özeldir (`~/.config/bellek/guncelleme.json`), vault'a yazılmaz.
- **Fork/kendi depon:** `bellek guncelleme ac --depo https://sunucu/sahip/depo` (yalnız düz https adresi).

### `0.126.2` öncesi klonlar için tek seferlik kayıpsız geçiş

2026-12-20'de `main` dalındaki otomatik bot yazar/ortak-yazar kayıtları temizlendi, `v0.126.1` etiketi ise taşınmadan
korundu. Yeni klonlar `v0.126.2` ve sonraki etiketlere kendiliğinden ileri sarar. Eski `main` geçmişinden açılmış
klonlar tasarımları gereği otomatik zorla sıfırlama yapmaz (`bellek guncelleme uygula` ayrışmış klonda durur).
Klonunuz temizse (`git status --porcelain` boşsa), yerel yedek dal bırakarak tek seferlik geçebilirsiniz:

```bash
cd ~/bellek-projects/bellek
git branch yedek-eski-main
git fetch origin main --tags
git checkout -B main v0.126.2
cd ~/bellek-vault && ./bellek update && ./bellek doctor
```

Yerel commit'iniz ya da kaydedilmemiş düzenlemeniz varsa önce kendi dalınızda koruyup inceledikten sonra aktarın.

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
