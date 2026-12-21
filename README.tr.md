# bellek

**Markdown-kanonik, deterministik, yerel ajan hafızası.** `bellek`, Claude Code, OpenCode, Codex,
Antigravity CLI (`agy`) ve Hermes oturumlarına kullanıcı tercihlerini, kararları, açık görevleri ve dersleri doğrulanmış
kaynaklarıyla hatırlatır. Yazma yolu ağ ya da model çağırmaz; doğruluk kaynağı insan-okur Markdown dosyalarıdır, SQLite
indeksi silinip yeniden kurulabilen bir türevdir. Sıfır dış bağımlılık: Python ≥ 3.10.12 stdlib.

> English: [README.md](README.md)

[Kısa örnek](#kısa-örnek) · [Hızlı başlangıç](#hızlı-başlangıç) · [Neden bellek](#neden-bellek) ·
[Otomasyon ve onaylar](#otomasyon-güvenlik-ve-onaylar) · [Kullanım istatistiği](#kullanım-istatistiği) ·
[Ek paketler ve Telegram](#ek-paketler-ve-telegram-bellek-extra) · [Belgeler](#belgeler)

## Kısa örnek

Vault klasörünüzde (`~/bellek-vault`) bir ajan CLI'si açıp normal çalışın — ya da doğrudan CLI'yi kullanın.

```bash
# 1. Bir kullanıcı tercihini kaynağıyla kaydedin ve açık görev ekleyin
bellek write --kind preference --text "Kullanıcıya dostum diye hitap edilir." \
  --source-type user --ref conv:2026-11-12 --quote "bana dostum de" --authored-by user \
  --entity kullanici --attribute hitap --tag hitap --tag ünvan
bellek task add "Holdout v2 üret" --due 2026-11-20

# 2. Sonraki oturumda oturum kartı ve ilgili kayıtlar kendiliğinden enjekte edilir.
#    Doğrudan da inceleyebilirsiniz:
bellek card
bellek recall "hitap" --explain          # neden döndü: terimler, r_idf, kapı, boost
```

Her kayıt `notes/` altında değişmez bir Markdown dosyası olarak saklanır ve yerelde git'e commit edilir (kendiliğinden
push yapılmaz). Bilgi değiştiğinde eski dosya üzerine yazılmaz; yeni kayıt onu deterministik biçimde geçersiz kılar ya
da itiraz eder.

## Hızlı başlangıç

### Kolay kurulum (ajanla, önerilen)

Herhangi bir klasörde bir ajan CLI'si (Claude Code, OpenCode, Codex, `agy`, …) açın ve şu mesajı gönderin:

```text
https://raw.githubusercontent.com/turkerinal/bellek/main/INSTALL.md dosyasını izleyerek bellek'i kur.
```

Önceden bir şey klonlamanız gerekmez: ajan [INSTALL.md](INSTALL.md)'yi okur, nelerin kurulup indirileceğini ve
açılacağını önce söyler, tek komutla (`bin/bellek setup ...`) kurar, doğrular (`./bellek doctor`) ve isteğe bağlı
özellikleri (gerekirse alternatif LLM uç noktası, GitHub yedeği, yeni sürüm bildirimi) sorar. GitHub görünümü:
https://github.com/turkerinal/bellek/blob/main/INSTALL.md

### Elle kurulum

```bash
git clone https://github.com/turkerinal/bellek.git ~/bellek-projects/bellek                  # kaynak; vault'a değil
~/bellek-projects/bellek/bin/bellek setup "$HOME/bellek-vault" --projects "$HOME/bellek-projects"
cd ~/bellek-vault && claude                                                                  # ya da: opencode / agy
```

### `setup` neleri ayarlar

- **Sihirbaz ve bayraklar:** terminalde bayraksız `bellek setup` (ya da `--sihirbaz`) önce dilinizi sorar, işletim
  sistemini ve kurulu ajan CLI'lerini tanır, **Enter** ile varsayılanlarla kurar (`o` ile özelleştirilebilir). Etkileşimsiz
  koşularda (ajanlar/betikler) `--dil tr|en|<dil adı>` ve `--sorusuz` kullanılır.
- **Vault ve projeler düzeni:** `~/bellek-vault/` (hafıza + `.bellek/motor/` içinde gömülü motor) ve
  `~/bellek-projects/` (vault dışında kod/proje çalışma klasörü, `bellek projects dir`) klasörlerini kurar, ikisini
  `~/.config/bellek/config.json`'a yazar. Var olan kasalar (eski `~/bellek` kurulumları dahil) yerinde yeniden
  kullanılır. Başka konum: `bellek setup <klasör> [--projects <klasör>]` (ya da `--no-projects`). Vault'a koyduğunuz
  Obsidian notları aranır; `pinned/` altındaki dosyalar her oturumun kartına girer.
- **Yalnız kasa içi kancalar:** kancalar ve yerleşik skill'ler (`bellek`, `bellek-doktor`) vault içine yazılır
  (`.claude/`, `.agents/`, `.opencode/`, `.codex/`); kullanıcı genelindeki CLI ayarlarına bir şey eklenmez
  (0.107.0'dan beri). `bin/bellek` kurulumsuz çalışır; isterseniz `pip install .` (ya da `-e .`) ile `bellek` komutu
  `PATH`'e eklenir.
- **Varsayılan açık üç özellik (hepsi fail-open, ek bayrak gerekmez):**
  1. **Yerel CPU vektör araması** (diskte ~451 MB / 0,44 GB; atlamak: `--no-vektor`; ayrıntı:
     [docs/vector-search.tr.md](docs/vector-search.tr.md)).
  2. **Anahtarsız gece LLM denetimi** (giriş yapılmış OpenCode veya Claude Code oturumunuzla; gece başına en çok 20 CLI
     çağrısı; atlamak: `--no-gece`; ayrıntı aşağıda).
  3. **Önerilen OpenChamber/OpenCode ayarları** (ikisi de yoksa dokunmaz; çakışan yerleşik hafıza/bilgi araçları kapalı,
     sıcak tutma ve sıkıştırma [docs/cache.tr.md](docs/cache.tr.md)'deki gibi; yedekli; güncelleme ve oturum başında
     yeniden bakılır; sizin sonraki değişikliğiniz korunur; görmek/geri almak: `./bellek openchamber`, hepsini uygulamak:
     `./bellek openchamber --uygula`, atlamak: `--no-openchamber` ya da `BELLEK_OPENCHAMBER=0`).
- **Desteklenen hostlar:** Claude Code, OpenCode (`--host opencode`, 1.x ve 2.x), Antigravity CLI (`agy`,
  `.agents/hooks.json` `setup` ile yazılır), Codex (`--host codex`, `/hooks` ile tek seferlik güven onayı) ve Hermes
  (`--host hermes`). Eski `--vektor` ve `--gece` bayrakları uyumluluk için kabul edilir. Host ayrıntıları:
  [docs/hosts.tr.md](docs/hosts.tr.md).

## Neden bellek

Ajan hafızası iki yoldan bozulur: model ne yazacağını unutur (hafıza boş kalır) ya da her şeyi yazar (hafıza kendi
yankısıyla dolar). `bellek` ikisini de modele bırakmak yerine **makine kapısına** bağlar:

| Sorun | `bellek`'in cevabı | Test |
|---|---|---|
| Hafıza sessizce kaybolur | Tek yazar (`flock`), atomik tek dosya, yerinde düzenleme yok | 8 paralel yazma: kayıp 0, yarım dosya 0 |
| Model kendi enjeksiyonunu geri yazar | Son 24 saatte enjekte edilen metin otomatik yolda reddedilir | `injection_echo` bandı |
| "Kaynak var" der ama yoktur | Her kayıt kaynak taşır; dosya alıntısı yazma anında **birebir** doğrulanır | sabit literal / bulunmayan alıntı reddi |
| Kaynak silinir, iddia kalır | Kayıt silinmez, `missing` olur, güveni ve sırası düşer | `stale` bandı |
| Eski bilgi döner | `supersedes` zinciri; eski dosyaya dokunulmaz, geçerlilik hesaplanır | `superseded` bandı |
| Proje bilgisi sızar | `scope` = proje kimliği; kapsam dışı kayıt hiç dönmez | `scope` bandı |
| Ajan dosyayı elle düzenler | `PreToolUse` kapısı vault'taki authored yolları **reddeder** | kanca testi |
| Ajan "çalışıyor" der ama testi koşmamıştır | Geliştirme modu: kod son testten sonra değiştiyse tur sonunda bir kez hatırlatır | `test_gelistirme` |
| Ajan iş bitirip kaydetmez | `Stop` bir kez engeller; yine yazılmazsa `SessionEnd` deterministik episode yazar | kanca testi |
| Model kendini "kullanıcı" sayar | `authored_by=user` yalnız kancanın yakaladığı gerçek kullanıcı mesajında alıntı bulunursa | `user_unverified` |
| Gizli bilgi hafızaya girer | API anahtarı / token desenleri reddedilir; `<private>…</private>` ayıklanır | `secret_detected` |
| Sessiz arıza | Her fail-open bir sayaç; `bellek status` kırmızıya döner | statik `except` denetimi |
| "Yedek var" ama çalışmaz | `bellek canary`: boş dizine aç, hash doğrula, yeniden kur, spot kontrol; kendi kırmızısını üretir | `--self-test` |

## Ölçüm (dürüst)

| Set | Kim yazdı | n | recall@5 | MRR |
|---|---|---|---|---|
| `tests/fixtures` (19 bant, donmuş + SHA-256) | motor yazarı | 57 | 1,000 | 1,000 |
| `tests/holdout` v1 (9 bant) | motoru görmeyen ayrı ajan | 65 | 0,923 | 0,923 |

Holdout v1 artık kör değil. Başarısız sorguları geliştirme sırasında incelendi. 0,892 (v0.128.0) → 0,908 (v0.129.0) →
0,923 (v0.130.0) artışı, daha önce başarısız olan iki sorgusuna karşılık gelen iki eşanlam grubundan geldi ("bütçe,
budget" ve "yazı tipi, font, typeface"). 0,923'ü yeni sorgular için bir tahmin olarak değil, bilinen vakalardaki
gerilemeyi gösteren bir geliştirme puanı olarak oku. Genellemeyi, sürüm dondurulduktan sonra yazılan kör setler ölçer.

Kendi setindeki 1,0 tek başına kanıt değildir; her eşik için **öldürücü test** vardır (eşiği bozunca ilgili bant
kırmızıya dönmek zorunda) ve kör bir holdout koşulmuştur. Salt sözcüksel modda eşanlamlı (`paraphrase`) bandı
**0,44**'tür — sözcüksel aramanın yapısal sınırı. Yazma anında `--tag` eşanlamlıları ve varsayılan yerel CPU vektör
araması (`bellek vektor`, kör testte kanca recall@5 0,58 → 0,75) bu açığı kapatır; CPU her zaman varsayılandır (isteğe
bağlı elle GPU: `./bellek vektor kur --gpu`). Ayrıntı: [`tests/holdout/README.md`](tests/holdout/README.md) ve
[docs/vector-search.tr.md](docs/vector-search.tr.md).

[Holdout6](tests/holdout6/README.md), 1.000 sentetik kayıt üzerinde 500 sorgu içeriyor. Vektörler kapalıyken
v0.130.0, yanıtı bilinen 350 sorguda **%96,57 Recall@5** ve **0,9657 MRR@5** elde etti. Yanıt beklenmeyen
150 sorgunun tamamında boş döndü. Bellek'in 450 isteme eklediği bağlam, cl100k_base ile ölçüldüğünde
v0.129.0'a göre %45,53 daha az token kullandı. Örnekler geliştirme sırasında incelendi. Raporda
v0.128.0 ile 100.000 kayda kadar yapılan ölçek ölçümleri de yer alıyor.

Canlı host kanaryası (Claude Code, araçlar kapalı, tek tur): vault'a yazılan, eğitim verisinde olamayacak bir kelime
modelin cevabında göründü — enjeksiyonun gerçekten sistem tarafına ulaştığını doğruluyor.

## Otomasyon, güvenlik ve onaylar

### Gece LLM denetimi (`bellek gece`)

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
  elle yönerge), ayarlar `~/.config/bellek/` altında `0600` izinle durur, kancalar susturulur (`BELLEK_KANCA=0`) ve gece
  başına varsayılan 20 CLI çağrısıyla sınırlıdır. Bayat dosya-kaynak alıntılarını (birebir kontrol + ikinci çağrı onayı)
  ve bayat `Durum (tarih):` pinned paragraflarını güvenle onarır. `--private` kayıtlar hiç gönderilmez; işlemler geri
  alınabilir (`restore`), hatalar sonraki oturum kartında ve `gece durum`'da görünür (`--tazele` şimdi ölçer;
  `./bellek gece bakim --kapat` 12 saatlik bakım zamanlayıcısını kaldırır).

### Zamanlanmış görevler (`bellek zamanla`)

Bir ajan istemini arayüz gerekmeden zamanında (Linux `systemd --user`, Windows Görev Zamanlayıcısı, macOS `launchd`)
kasada başsız çalıştırır ve sonucu episode olarak kaydeder. `--yaz` verilmezse salt okunurdur; ajan oturumundan `--yaz`
iş eklemek onayınızı ister. İş listesi cihazda durur (`~/.config/bellek/zamanla.json`), kasaya girmez.

```bash
./bellek zamanla ekle sabah-ozet --istem "Dünkü kayıtları ve açık görevleri özetle" --saat 08:30 --ajan claude
./bellek zamanla liste
./bellek zamanla calistir sabah-ozet
./bellek zamanla sil sabah-ozet
```

### Üç onay düzeyi ve otonom mod (`bellek iste`, `bellek otonom`)

Her ajan komutu OpenCode, Claude Code, `agy` ve Telegram'da ortak olan üç düzeyden birine girer:

| Düzey | Kapsamı |
|---|---|
| Onaysız | okuma, proje içi düzenleme, test, yerel commit/dal işleri, hafıza yazma, vault senkronu, kendi GitHub hesabının deposuna olağan `git push`, geçici/test/yeniden üretilebilir/git'in geri getirebildiği dosyaları, komutun çalıştığı proje klasörünün içindekileri ve proje klasörünün `tmp/` altını silmek |
| Tek dokunuş | geri alınabilir ama geniş etkili: başkasının deposuna gönderim, `gh release create/upload/edit`, `gh repo fork/rename/archive`, `gh workflow …`, gizli depo açan `gh repo create`, vault'ta git işlemleri, `commit --onayla`, öneri kararları, cihaz/otomatik senkron ayarı, resmi depodan paket. **Yeni kasalarda sorulmadan yapılır** (otonom mod; sorulması için `setup --otonom kapali` ya da `./bellek otonom kapat`) |
| Yıkıcı (PIN düzeyi) | root komutu (`bellek iste` ile çalıştırılmaz: root olarak yalnız isteğe bağlı `bellek yetki` kataloğu çalışır), geri alınamaz silme (proje dışındaki tek dosya, hedefi belirsiz silme, SSH ile silme, `DROP TABLE`), paket yayımlama (`npm publish`, `twine upload`), uzaktaki geçmişi yeniden yazan gönderim, depo silme/görünürlük değiştirme, sır ya da vault içeriğini dışarı gönderme, ödeme, onay sistemini gevşetme (`policy.json`, kancalar, `is izin`, `cihaz yonetici-ol`, `cihaz ozel ac`) |

Ajan `./bellek iste --neden "<neden>" -- <komut>` ile sorar; bellek gösterdiği komutu aynen ve bir kez çalıştırır.
Yıkıcı işler her zaman sorulur (ekranda/sohbette uyarıyla tek onay, Telegram'da rastgele 4 haneli kod; sabit PIN
0.105.0'da kaldırıldı). Onayla'ya basacak kimse yoksa `./bellek otonom ac` (ya da desteklendiği yerde `--pin`) kullanılır.
İsteğe bağlı dar şifresiz bakım komutları (her seferinde onayla): [docs/sudo.tr.md](docs/sudo.tr.md) (`bellek yetki`).
Tehdit modeli ve Telegram onayı ayrıntıları: [docs/uzak-onay.tr.md](docs/uzak-onay.tr.md).

### Uzun işleri sürdürme (OpenCode 2)

Uzun bir işi normal bir cümleyle verin. Ajan `bellek_step` aracıyla hedefi, doğruladığı ilerlemeyi ve sıradaki adımı
yerel oturum durumunda saklayabilir; sıkıştırmada ve aynı sohbette "devam et" yazınca geri gelir, "dur" veya "iptal et"
temizler. Ajan son araç çağrısında devam isterse başarılı turun ardından aynı sohbet otomatik sürer — her kullanıcı
mesajı için en fazla **3 ek tur** (model kotası kullanır). Aynı ilerleme metni, kesinti, hata veya araya giren başka bir
araç devamı iptal eder; ajanın bunu istemesi ve hostun açık kalması gerekir. `BELLEK_STEP=0` aracı kapatır.

### Taze bağlamda inceleme, paralel worktree ve geliştirme modu

- **Değişiklik incelemesi:** `./bellek devret --review` yalnız tanımı, diff'i ve test sonuçlarını (oturum geçmişi ve
  hafıza kartı olmadan) salt okunur bir ajana verir; yanıt `BLOCKING` / `NON-BLOCKING` / `TESTS MISSING` /
  `VERDICT: PASS|FAIL` biçimindedir. Bkz. [docs/review.tr.md](docs/review.tr.md).
- **Paralel geliştirme:** `./bellek devret --mode yaz --worktree --cwd PROJE --to claude,agy --pay "claude=uygulama" --pay "agy=testler" "ortak görev"`
  ajanları `bellek projects dir` altındaki temiz, güvendiğiniz bir Git kökünde ayrı dal ve worktree'lerde çalıştırır
  (`--mode yaz --devam dv-…` ile sürdürülür). İnceleme, birleştirme ve temizlik size aittir.
- **Geliştirme modu:** bir git deposunda ilk kod düzenlemesinde kendiliğinden açılır (kısa önce-test protokolü + tur sonu
  test hatırlatması; kapatmak: `BELLEK_GELISTIRME=0`). Bkz. [docs/development-mode.tr.md](docs/development-mode.tr.md).

## Kullanım istatistiği

`./bellek istatistik` gerçekte kullanılan model ve akıl yürütme eforunu, token miktarını, her havuzun bildirdiği kotayı
ve model değişimlerinin kanıta dayalı nedenlerini (`kota`, `kota-olasi`, `hata`, `elle`, `efor`, `bilinmiyor`) özetler.
Tur sonunda hostun kendi yerel kaydından anonim olarak toplanır — ek model çağrısı yok, sohbet metni, hesap adı ya da
dosya yolu yok.

- **Doğrulanmış kapsam:** Claude Code (`transcript_path`), Codex (`transcript_path`) ve OpenCode 2 (`opencode.db`, bağlı
  alt ajanlar dahil).
- **Sınırlar:** `agy` ve Hermes toplanmaz (kancalarında model verisi yoktur); bilinmeyen efor `?` olarak kalır; ayrı
  döküm dosyasında duran Claude Code alt ajanları sayılmaz; yeni döküm parçası 8 MiB'ı aşan turlar atlanır; kurulum
  öncesi geçmiş geriye dönük doldurulmaz. Kapatmak: `BELLEK_ISTATISTIK=0`.

Ayrıntı: [docs/usage-stats.tr.md](docs/usage-stats.tr.md).

## Ek paketler ve Telegram (`bellek-extra`)

İsteğe bağlı eklentiler ayrı, herkese açık [bellek-extra](https://github.com/turkerinal/bellek-extra) deposunda
toplanır; hiçbir şey kendiliğinden kurulmaz. `./bellek extra liste` paketleri listeler, `goster <ad>` ayrıntı gösterir,
`kur <ad>` projeler klasörüne kopyalar (ajan paketin `AGENTS.md` adımlarını yalnız onayınızla uygular). Katalog
`.bellek/extra/` altında durur (oturum kartına girmez); tetik sözcükleri eşleşirse oturumda en çok bir kez çevrimdışı
tek satırlık öneri gösterilir.

### Telegram asistanı ve uzak onay (`telegram-yonlendirici`)

- **Kapsam:** Python standart kütüphanesiyle yazılmış, **tek bir Telegram sohbetini** OpenCode, Claude Code ya da `agy`
  üzerinde çalışan kalıcı bir kişisel asistan oturumuna bağlayan bottur (kurulu tek CLI yeterlidir; `agy`'yi asistan
  yapmak açık onay ister). Asistan işleri izlenen iş oturumlarına dağıtır, izin düğmelerini iletir, kısa özetleri
  bildirir; `/dur`, `/bekleyen`, `/kota`, isteğe bağlı yerel sesli mesaj (STT/TTS) ve `bellek iste` için isteğe bağlı
  uzak onay sunar.
- **Sınırlar:** yalnız eşleştirilmiş tek Telegram hesabını dinler. Uzak onay **varsayılan kapalıdır** (kendi
  terminalinizde `./bellek uzak-onay kur` ile açılır; tek dokunuş için `telegram-yonlendirici` ≥ 0.8.0, PIN düzeyi için
  ≥ 0.10.0 gerekir). PIN düzeyindeki işlerde bellek eşleşmiş sohbete tek kullanımlık rastgele 4 haneli kod gönderir — bu
  kod ezberlenmiş ayrı bir sırrı değil o sohbete erişimi kanıtlar; kilidi açık sohbete erişen herkes onaylayabilir.
  14.000 karakteri aşan onay metinleri uzaktan sorulmaz.

### `bellek-extra` içindeki diğer paketler

- **OpenChamber kota uzantıları:** bir LLM sağlayıcı hesabının ya da `agy`'nin (Gemini ve Claude/GPT,
  5 saatlik ve haftalık) kota yüzdelerini OpenChamber'ın Kullanım sayfasında gösterir.
- **Yerel Türkçe sesli okuma (`ses`):** yalnız `127.0.0.1`'de dinleyen yerel EMA Lightning TTS sunucusu
  (`./bellek extra goster ses`).
- **Güvenlik denetim takımı (`guvenlik`):** kapsam korumalı kod, web, ev ağı ve yerel makine taramaları ile kaynak
  öncelikli denetim akışı.

Ayrıntı: [docs/extra.tr.md](docs/extra.tr.md).

## GitHub'a yedek, senkron ve çok cihaz

- **Gizli yedek ve sır taraması:** `./bellek github kur` vault'u **gizli** bir GitHub deposuna yedekler ve cihazları
  kendiliğinden senkronlar; `./bellek gizlilik` her gönderimden önce sır arar (`bellek gizlilik --path <dizin>` vault
  gerekmeden herhangi bir git deposunu tarar).
- **Cihaz yedeği (`cihaz-yedek/`):** yalnız cihazda duranlar (cihaz kimliği, `~/.config/bellek`, Telegram belirteci ve
  eşleşmesi, MCP girişleri, elle eklenen skill'ler, kasaya bağlı projelerin gönderilmemiş işi) `bellek sync` ile gizli
  kasanın içinde taşınır, yeni cihazda `./bellek setup` ile yerine konur; öbür projeler yalnız listelenir, kopyalanmaz.
- **Birden çok cihaz, bir yönetici:** cihazlara `bellek cihaz tanit --ad <ad>` ile ad verin, sürekli açık olanı kendi
  terminalinizde `bellek cihaz yonetici-ol` ile yönetici yapın (gece denetimi, bakım ve motor güncellemesi artık yalnız
  orada çalışır), öbür cihazları `bellek cihaz mod dalli` ile kendi `cihaz/<id>` dallarına geçirin (yöneticide
  `bellek sync --zamanlayici kur [--aralik 5]` birleştirme zamanlayıcısını kurar). Tek bir cihaza görev bırakmak için
  `bellek task add --cihaz <ad>`, komut işi vermek için `bellek is ver <cihaz> --baslik "…" -- <komut>` kullanılır
  (yalnız `bellek is izin` ile izin verilen ölçüde çalışır; varsayılan kapalı).

Ayrıntı: [docs/github-backup.tr.md](docs/github-backup.tr.md) ([cihaz yedeği](docs/github-backup.tr.md#cihaz-yedeği),
[birden çok cihaz](docs/github-backup.tr.md#birden-çok-cihaz-bir-yönetici)).

## Ortak MCP ve skill'ler

Kasa kökünde `bellek ortak` eksikleri gösterir, `bellek ortak --uygula` eksik tanımları OpenCode, Claude Code, `agy`,
Codex ve yapılandırılmış Hermes profillerine ekler. Kaynakta kapalı sunucular kapalı eklenir (Claude'da yalnız o kasaya
aittir), mevcut ayarlar korunur, OAuth uç noktaları hesap bilgisi olmadan kapalı eklenir (ilgili CLI'da ayrı giriş
yapılır). Taşınabilir skill'ler yerel yasak kuralları değişmeden bağlanır. Dışlama listeleri
`~/.config/bellek/ortak.json` içindeki `haric_mcp` ve `haric_skill` alanlarındadır. Codex TOML için Python 3.11+ veya
`tomli`, mevcut Hermes YAML ayarları için `PyYAML` gerekir. Okunamayan dosyalara dokunulmaz ve bildirilir.

## Günlük kullanım ve sağlık

`bellek --help` günlük komutları, `bellek --help-all` bütün komutları, `bellek <komut> --help` seçenekleri gösterir.

```bash
bellek write --kind preference --text "<tercih>" --session <oturum> --user-quote "<kullanıcının kendi sözleri>"
bellek recall "sunucu portu" --as-of 2026-03-01T00:00:00Z    # o tarihte geçerli olan
bellek task done <id>
bellek show <id> [@kısa ...]                                 # en çok 10 kimlik, verilen sırayla, yinelenen bir kez
bellek show @kısa --detay                                    # ham üst bilgi, kaynak özeti, alıntı ve geçmiş
bellek proposals show <id> --detay                           # kanıt özetlerini de göster
bellek dispute <id> --reason "yanlış ölçüm"                  # dosya değişmez, karar kaydı yazılır
bellek card --breakdown [--short-ids off]                    # kartın önek/kimlik/metin karakter payı
bellek recap --days 7                                        # son olaylar
bellek prefs ekonomik                                        # normal | ekonomik | manuel
bellek prefs --short-ids off                                 # [@xxxx] kısa kimlikleri aç/kapat (varsayılan açık)
bellek prefs --dikkat off                                    # karttaki bekleyen dikkat satırını kapat (varsayılan açık)
bellek prefs --reply-language Turkish                        # yanıt dilini kartın ilk satırına koy (`off` kaldırır)
bellek update --check && bellek update                       # gömülü motoru yenile (başarısızsa geri alır)
bellek rollback
bellek doctor && bellek status
bellek istatistik --gun 7 --donem gun                        # yerel anonim model/efor/token/kota özeti
bellek ders denetle [--baseline-yaz]                         # aktif derslerin test/kural kanıtı denetimi
bellek karar denetle                                         # aktif kararlarda eksik referans denetimi (salt okunur)
bellek backup && bellek canary <arşiv>                       # yedek + aç/doğrula/yeniden kur denetimi
```

- **Kayıt türleri:** `fact`, `preference`, `procedure` (+`skill`), `decision`, `episode`, `lesson` (`--pattern`,
  `--why-wrong`), `task` (`open|done`, `--due`). `--private` kayıtlar karta girmez ve gece LLM turlarına hiç gönderilmez;
  kimlik, IBAN ve kart numaraları tarayıcıda reddedilir.
- **Sağlık panosu (`bellek status`):** son 7 günün olaylarını eskilerden ayırır (`--detay` geçmişi gösterir); açık yerel
  iç hatalar yaşından bağımsız sayılır. Açık arıza ya da kritik senkron sorunu kırmızı, senkron uyarısı ya da eşik üstü
  bayatlık sarı, diğer durumlar yeşildir. Bildirim için `bellek status --json` çıktısından yalnız `pano` nesnesini alın
  (ölçüm yoksa `bayat_oran` ve `oneriler` `null` olur; üst düzey `senkron` hedef ve hata metni içerebilir).
- **Güncelleme ve hatalar:** oturum başında yeni imzalı `vX.Y.Z` etiketi varsa ajan güncellemeyi önerir ve yalnız
  onayınızla `./bellek guncelleme uygula` çalıştırır (kapatmak: `bellek guncelleme kapat`). İç hatalar yerelde kaydedilir;
  `bellek hata bildir <id>` kişisel bilgisiz bir issue taslağı basar. Ayrıntı:
  [docs/updates-and-errors.tr.md](docs/updates-and-errors.tr.md).

## Belgeler

| Konu | Rehber |
|---|---|
| Ajan ve elle kurulum | [INSTALL.md](INSTALL.md) |
| Mimari, düzen ve sıralama | [docs/architecture.tr.md](docs/architecture.tr.md) |
| Host ayrıntıları (`agy`, OpenChamber, OpenCode) | [docs/hosts.tr.md](docs/hosts.tr.md) |
| Önbellek, sıcak tutma ve sıkıştırma | [docs/cache.tr.md](docs/cache.tr.md) |
| Yerel vektör araması (CPU ve isteğe bağlı GPU) | [docs/vector-search.tr.md](docs/vector-search.tr.md) |
| Kullanım istatistiği (`bellek istatistik`) | [docs/usage-stats.tr.md](docs/usage-stats.tr.md) |
| Onay düzeyleri, otonom mod ve Telegram | [docs/uzak-onay.tr.md](docs/uzak-onay.tr.md) |
| Dar sudo yetkisi (`bellek yetki`) | [docs/sudo.tr.md](docs/sudo.tr.md) |
| Ek paketler (`bellek-extra`) | [docs/extra.tr.md](docs/extra.tr.md) |
| GitHub yedeği, cihaz yedeği ve çok cihaz | [docs/github-backup.tr.md](docs/github-backup.tr.md) |
| Taze bağlamda değişiklik incelemesi | [docs/review.tr.md](docs/review.tr.md) |
| Geliştirme modu | [docs/development-mode.tr.md](docs/development-mode.tr.md) |
| Güncelleme ve hata bildirimi | [docs/updates-and-errors.tr.md](docs/updates-and-errors.tr.md) |
| Tasarım kararları ve artık riskler | [docs/DECISIONS.md](docs/DECISIONS.md) · [docs/RESIDUAL-RISK.md](docs/RESIDUAL-RISK.md) |

## Test ve motor geliştirme

```text
~/bellek-vault/                vault — ikinci beyin (ajan CLI'leri burada açılır)
├── notes/ pinned/ current/ …  hafıza
└── .bellek/motor/             çalışan motor (korumalı; kancalar çağırır)
~/bellek-projects/             varsayılan proje çalışma klasörü (vault dışında)
└── bellek/                    motorun geliştirme deposu (git) — düzenlenebilir
```

`~/bellek-projects/bellek/` içinde geliştirin, testleri koşun, ardından vault kökünde `./bellek update` çalıştırın
(`.bellek/motor/SOURCE`'tan okur; duman testi başarısızsa geri alır):

```bash
python3 -m unittest discover -s tests -t .         # tam stdlib test takımı
python3 scripts/fixture_run.py                     # donmuş fixture, bant kırılımı
python3 scripts/fixture_run.py --no-manifest --corpus tests/holdout/corpus.json --cases tests/holdout/cases.json
python3 scripts/holdout6.py
python3 scripts/perf_olcek.py --sizes 100 1000 --samples 8
python3 scripts/kurulum_sinama.py                  # temiz HOME uçtan uca kurulum sınaması (ağsız, adım adım PASS/FAIL)
```

## Bilinen sınırlar

- **Her dil, her yazı:** kayıtlar kullanıcının dilinde yazılır ve aranır (İngilizce, Almanca, Rusça, Arapça, Hintçe,
  Bengalce, Tamilce, Tayca, Khmerce, Birmanca, Çince, Japonca, Korece ve Vietnamcada uçtan uca denendi). Hafif ek budama
  yalnız Türkçe içindir; boşluksuz yazılar karakter ikililerine bölünür. CLI'nin kendi iletileri şimdilik Türkçe.
- **Sözcüksel ve vektör arama:** salt sözcüksel arama (`--no-vektor` ya da çevrimdışı) eşanlamlı ve çapraz dil
  sorgularda zayıftır (holdout `paraphrase` 0,44). Yerel CPU vektör araması bu açığı büyük ölçüde kapatır, ancak boş
  dönmesi gereken sorgularda daha sık sonuç döndürür (kör v3: 10 vakadan 4'ü).
- **Yazma kapısı sınırı:** `PreToolUse` vault yollarında dosya araçlarını durdurur, ancak `bash` üzerinden keyfi yazmayı
  önleyemez (`doctor` yetim/geçersiz not olarak işaretler); gerçek sınır işletim sistemi izinleridir.
- **Kullanıcı alıntısı doğrulaması:** `authored_by=user` kancanın yakaladığı mesajlara dayanır; kanca yoksa yalnız
  etkileşimli terminal geçer.
- **Host doğrulaması:** Claude Code, OpenCode, Codex ve `agy` (1.5.14) gerçek host ve modelle canlı doğrulandı; Hermes
  yalnız host API sözleşmesiyle test edildi. Geliştirme modu Claude Code 2.1.330 ve OpenCode 2.3.2'de canlı, Codex ve
  `agy`'de sözleşme testiyle doğrulandı.
- **İşletim sistemleri:** Linux ve Windows 11 tüm test takımından ve uçtan uca gece zamanlamasından geçer (Windows'ta
  Claude Code kancaları Git Bash ister, vektör araması için `--vcredist` ile Visual C++ çalışma kitaplığı gerekir,
  `yetki` ve NTFS izin denetimi yoktur, gece görevi yalnız kullanıcı oturumu açıkken çalışır). macOS (`launchd`) yalnız
  birim testleriyle sınandı.
- **Geçici eşikler:** sayısal eşiklerin çoğu `PROVISIONAL`'dır ve gerçek kullanım vakalarıyla geliştirilmek üzere
  tasarlanmıştır.

## Lisans

bellek, **GNU Affero Genel Kamu Lisansı v3.0 ya da sonraki sürümleri** ([LICENSE](LICENSE)) ve [NOTICE](NOTICE)
dosyasındaki ek atıf şartlarıyla özgür yazılımdır. Kısaca:

- **Olduğu gibi kullanmak**, kişisel olarak, şirket içinde ya da bulut hizmeti olarak serbesttir; sizden bir şey istemez.
- **Değiştirilmiş bir sürümü paylaşırsanız**, dağıtarak ya da ağ üzerinden kullanıcılara sunarak, kaynak kodunu aynı
  lisansla yayımlamanız, değiştirildiğini belirtmeniz ve `Based on bellek — https://github.com/turkerinal/bellek` atfını
  korumanız gerekir.
- **Ücret yoktur.** Katkılarınız memnuniyetle karşılanır: [CONTRIBUTING.md](CONTRIBUTING.md).
