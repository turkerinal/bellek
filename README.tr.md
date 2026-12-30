# bellek

**Yapay zekâ kod ajanları için yerel hafıza; düz Markdown dosyalarında.** `bellek`, Claude Code, OpenCode, Codex,
Antigravity CLI (`agy`) ve Hermes'e tercihlerinizi, kararlarınızı, açık görevlerinizi ve derslerinizi kaynağıyla
hatırlatır. Kayıtlar bilgisayarınızda okunabilir dosyalardır; arama indeksi silinip onlardan yeniden kurulabilir. Kayıt
yazmak ağa çıkmaz, model çağırmaz. Yalnız Python ≥ 3.10.12 ve git ister, başka bağımlılığı yoktur.

> English: [README.md](README.md)

[Kısa örnek](#kısa-örnek) · [Kurulum](#kurulum) · [Günlük komutlar](#günlük-komutlar) · [Özellikler](#özellikler) ·
[Ölçüm](#ölçüm) · [Bilinen sınırlar](#bilinen-sınırlar) · [Belgeler](#belgeler) · [Lisans](#lisans)

## Kısa örnek

[Kurulumdan](#kurulum) sonra kasa klasöründe ilk kaydınızı yazıp yeniden bulun:

```bash
cd ~/bellek-vault
./bellek write --kind preference --text "Yanıtlar kısa ve sade Türkçe olsun."
./bellek recall "kısa yanıt"
```

`recall` kaydedilen kaydı yazdırır (kısa kimlik sizde farklı olabilir):

```text
- [@pmhl] (preference, agent-written, confidence 0.80) Yanıtlar kısa ve sade Türkçe olsun.
```

Ajanla çalışırken elle aramanız gerekmez: kasa klasöründe bir ajan CLI'si açtığınızda ilgili kayıtlar ve açık görevler
oturuma kendiliğinden eklenir.

## Kurulum

**Ajanla (önerilen).** Herhangi bir klasörde bir ajan CLI'si açın ve şunu gönderin:

```text
https://raw.githubusercontent.com/turkerinal/bellek/main/INSTALL.md dosyasını izleyerek bellek'i kur.
```

Ajan nelerin kurulup indirileceğini söyler, kurar, sonucu denetler ve isteğe bağlı özellikleri sorar.

**Elle:**

```bash
git clone https://github.com/turkerinal/bellek.git ~/bellek-projects/bellek    # kaynak; kasaya değil
~/bellek-projects/bellek/bin/bellek setup "$HOME/bellek-vault" --projects "$HOME/bellek-projects"
cd ~/bellek-vault && claude                                                    # ya da: opencode / agy
```

Bu, `~/bellek-vault` (hafızanız) ve `~/bellek-projects` (işleriniz) klasörlerini kurar. Kancalar yalnız kasanın içine
yazılır. `setup` şunları da açar; her biri atlanabilir:

| Varsayılan açık | Bilmeniz gereken | Atlamak için |
|---|---|---|
| Yerel vektör araması | model indirir; diskte ~451 MB, CPU'da çalışır | `--no-vektor` |
| Gece LLM denetimi | kayıt metinlerini kendi OpenCode ya da Claude Code sağlayıcınıza gönderir; koşu başına en çok 10000 çağrı, günde en çok iki koşu, [ayarlanabilir](docs/automation.tr.md); `--private` kayıtlar hiç gönderilmez | `--no-gece` |
| Önerilen OpenChamber/OpenCode ayarları | yalnız biri kuruluysa; dosyalar önce yedeklenir | `--no-openchamber` |
| Otonom mod | geri alınabilir ama geniş etkili işler sorulmadan yapılır; yıkıcı işler her zaman sorulur | `--otonom kapali` |

Ayrıntı: [`setup` neleri ayarlar](docs/setup.tr.md) · [onay düzeyleri](docs/uzak-onay.tr.md).

## Günlük komutlar

Kasa klasöründe çalıştırın:

```bash
./bellek write --kind decision --text "PostgreSQL seçildi."    # kayıt yaz
./bellek recall "veritabanı"                                   # ara
./bellek show <id>                                             # tek kayıt, kaynağıyla
./bellek task add "Alan adını yenile"                          # görev ekle
./bellek task done <id>                                        # görevi kapat
./bellek card                                                  # ajanın oturum başında gördüğü
./bellek doctor && ./bellek status                             # sağlık denetimi
./bellek update --check && ./bellek update                     # motoru yenile
```

`./bellek --help` günlük komutları, `./bellek <komut> --help` seçenekleri ve örnekleri gösterir. Devamı:
[komutlar, kayıt türleri ve sağlık](docs/commands.tr.md).

## Özellikler

- **Kaynak denetlenir:** her kayıt kaynağını taşır; dosyadan yapılan alıntı yazılırken sözcüğü sözcüğüne doğrulanır.
- **Geçmiş korunur:** kayıtlar düzenlenmez; yenisi eskisinin yerini alır ya da ona itiraz eder, her yazma yerel bir git
  commit'idir, kendiliğinden push yapılmaz ([mimari ve önlemler](docs/architecture.tr.md)).
- **Projeler ayrı kalır:** bir projeye ait kayıt başka projede dönmez.
- **Gizli bilgi reddedilir:** API anahtarına ya da belirtece benzeyen metin yazılırken geri çevrilir.
- **Üç onay düzeyi:** ajan komutları serbest çalışır, tek dokunuş ister ya da size her zaman sorulur
  ([onaylar ve Telegram](docs/uzak-onay.tr.md)).
- **Gece denetimi, zamanlanmış ve web görevleri:** yinelenen kayıtlar gece incelenir; kendi ajan istemlerinizi
  zamanlayabilir ya da çalışan web işlerini salt okunur izleyebilirsiniz (`bellek web izle`)
  ([otomasyon](docs/automation.tr.md)).
- **Ajanlar arası çalışma:** işi başka ajana devredin, [taze bağlamda inceletin](docs/review.tr.md) ya da
  [paralel worktree'lerde](docs/automation.tr.md#paralel-worktree-bellek-devret---worktree) çalıştırın.
- **İşe göre model:** hafif iş ucuz modele, zor iş güçlü modele gider; cihazınızdaki araç ve kotalara bakar, değişikliği
  önerir ve onayınız olmadan uygulamaz ([ayrıntı](docs/models.tr.md)).
- **Geliştirme modu:** kod değişince ajana testleri koşmasını hatırlatır ([ayrıntı](docs/development-mode.tr.md)).
- **Gizli GitHub yedeği ve birden çok cihaz:** kendi gizli deponuz üzerinden isteğe bağlı senkron
  ([yedek ve cihazlar](docs/github-backup.tr.md)).
- **Kullanım istatistiği:** model, token ve kotaların yerel ve anonim özeti ([ayrıntı](docs/usage-stats.tr.md)).
- **Ek paketler:** Telegram asistanı, Türkçe sesli okuma ve başkaları
  [bellek-extra](https://github.com/turkerinal/bellek-extra) deposundadır; yalnız siz isterseniz kurulur.
  Tek istisna, Linux'ta kendiliğinden kurulan `bellek-servis` denetim ve yedek servisidir ([ekler](docs/extra.tr.md)).

## Ölçüm

| Set | Sorgu | Recall@5 | Nasıl okunmalı |
|---|---|---|---|
| Kendi fixture'ları | 57 | 1,000 | motorun yazarı yazdı; tek başına kanıt değil |
| Holdout v1 | 65 | 0,923 | artık kör değil: başarısız sorguları geliştirmede incelendi |
| Holdout6, vektör kapalı | yanıtı bilinen 350 | %96,57 | sentetik; geliştirmede kullanıldı |

- Bunlar bilinen vakalardaki gerilemeyi gösteren geliştirme puanlarıdır, yeni sorgular için tahmin değildir.
- Holdout6'da boş dönmesi gereken 150 sorgunun hepsi vektör kapalıyken boş döndü.
- Vektörsüz aramada eşanlamlı sorgular yalnız **0,44**'e ulaşır. Kör bir testte vektör araması, otomatik bağlamın
  Recall@5 değerini 0,58'den 0,75'e çıkardı.

Yöntemler, sürümler ve bütün sonuçlar: [ölçüm](docs/measurement.tr.md).

## Bilinen sınırlar

- **Eşanlamlılar:** vektörsüz arama eşanlamlılarda ve diller arasında zayıftır. Vektör araması yardımcı olur ama boş
  dönmesi gereken sorguda daha sık sonuç döndürür (kör testte 10 vakadan 4'ü).
- **Güvenlik sınırı değildir:** yazma kapısı dosya araçlarını durdurur, ama her kabuk komutunun kasaya yazmasını
  önleyemez; gerçek sınır işletim sisteminizin izinleridir.
- **Platformlar:** Linux ve Windows 11 tüm test takımından geçer; Windows birkaç ek ister. macOS yalnız birim
  testleriyle sınandı.
- **Ajanlar:** Claude Code, OpenCode, Codex ve `agy` canlı doğrulandı; Hermes yalnız API sözleşmesiyle.
- **Dil:** kayıtlar her dilde çalışır, ama komut satırının kendi iletileri şimdilik Türkçedir.
- **Eşikler:** sayısal eşiklerin çoğu geçicidir.

Tam liste: [bilinen sınırlar](docs/limitations.tr.md).

## Belgeler

| Konu | Rehber |
|---|---|
| Adım adım kurulum (İngilizce) | [INSTALL.md](INSTALL.md) |
| `setup` neleri ayarlar | [docs/setup.tr.md](docs/setup.tr.md) |
| Komutlar, kayıt türleri ve sağlık | [docs/commands.tr.md](docs/commands.tr.md) |
| Gece denetimi, zamanlanmış görevler ve uzun işler | [docs/automation.tr.md](docs/automation.tr.md) |
| Başka cihazdaki ajana iş vermek | [docs/kutu.tr.md](docs/kutu.tr.md) |
| Onay düzeyleri, otonom mod ve Telegram | [docs/uzak-onay.tr.md](docs/uzak-onay.tr.md) |
| Dar sudo yetkisi | [docs/sudo.tr.md](docs/sudo.tr.md) |
| Öteki cihazların parolası | [docs/device-passwords.tr.md](docs/device-passwords.tr.md) |
| GitHub yedeği ve birden çok cihaz | [docs/github-backup.tr.md](docs/github-backup.tr.md) |
| Ajan ayrıntıları, ortak MCP ve skill'ler | [docs/hosts.tr.md](docs/hosts.tr.md) |
| Vektör araması | [docs/vector-search.tr.md](docs/vector-search.tr.md) |
| Önbellek, sıcak tutma ve sıkıştırma | [docs/cache.tr.md](docs/cache.tr.md) |
| Taze bağlamda değişiklik incelemesi | [docs/review.tr.md](docs/review.tr.md) |
| Geliştirme modu | [docs/development-mode.tr.md](docs/development-mode.tr.md) |
| Kullanım istatistiği | [docs/usage-stats.tr.md](docs/usage-stats.tr.md) |
| Ek paketler | [docs/extra.tr.md](docs/extra.tr.md) |
| Güncelleme ve hata bildirimi | [docs/updates-and-errors.tr.md](docs/updates-and-errors.tr.md) |
| Ölçüm | [docs/measurement.tr.md](docs/measurement.tr.md) |
| Bilinen sınırlar | [docs/limitations.tr.md](docs/limitations.tr.md) |
| Mimari, önlemler ve motor geliştirme | [docs/architecture.tr.md](docs/architecture.tr.md) |
| Tasarım kararları ve artık riskler | [docs/DECISIONS.md](docs/DECISIONS.md) · [docs/RESIDUAL-RISK.md](docs/RESIDUAL-RISK.md) |

## Lisans

bellek, **GNU Affero Genel Kamu Lisansı v3.0 ya da sonraki sürümleri** ([LICENSE](LICENSE)) ve [NOTICE](NOTICE)
dosyasındaki ek atıf şartlarıyla özgür yazılımdır. Kısaca:

- **Olduğu gibi kullanmak**, kişisel olarak, şirket içinde ya da bulut hizmeti olarak serbesttir; sizden bir şey istemez.
- **Değiştirilmiş bir sürümü paylaşırsanız**, dağıtarak ya da ağ üzerinden kullanıcılara sunarak, kaynak kodunu aynı
  lisansla yayımlamanız, değiştirildiğini belirtmeniz ve `Based on bellek — https://github.com/turkerinal/bellek` atfını
  korumanız gerekir.
- **Ücret yoktur.** Katkılarınız memnuniyetle karşılanır: [CONTRIBUTING.md](CONTRIBUTING.md).
