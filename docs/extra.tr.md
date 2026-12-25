# Ek paketler (`bellek extra`)

Bazı isteğe bağlı özellikler motorun dışında, ayrı bir katalog deposunda yaşar (varsayılan:
`https://github.com/turkerinal/bellek-extra.git`). Aşağıdaki `bellek-servis` dışında bellek
kaynağında hiçbir paket adı ya da katalog içeriği yoktur; motor yalnız katalog biçimini bilir. Katalog **senin** vault'una çekilir ve orada kalır.

## Ek paket nedir?

Ek paket, bir ajanın senin için kurabileceği küçük bir klasördür (örneğin OpenChamber için bir arayüz
uzantısı). Tek istisna olan `bellek-servis` dışında kendiliğinden **kurulmaz**. `bellek extra kur` paket
klasörünü projeler klasörüne kopyalar; paketten hiçbir şeyi çalıştırmaz.

Katalog (depo kökündeki `katalog.json`) paketleri ad, sürüm, yol, Türkçe ve İngilizce kısa özet ve uzun
açıklama, tetik sözcükleri, gerekenler ve kurulum dosyasıyla (genellikle `AGENTS.md`) listeler.

## Kendiliğinden kurulan tek paket: `bellek-servis`

`bellek-servis` arka planda çalışan küçük bir servistir: kasayı 15 dakikada bir denetler, açılıp doğrulanmış son 7 günlük
yedeği `~/.local/state/bellek-servis/yedek` altında tutar ve `extra kur` ile kurduğunuz paketleri günceller. Telegram
asistanı kuruluysa sorunları oraya bildirir, değilse sistem günlüğüne yazar. Varsayılan olarak hiçbir yapay zekâ modeline sormaz.

- **Sormadan kurulur:** `setup` kurar; eksikse `bellek update` ya da arka plandaki güncelleme denetimi tamamlar. Kurulum,
  kapatma komutunu da içeren tek satır yazar. Ağ yoksa ya da kurulum başarısızsa `setup` ve `update` bozulmaz; sonra
  yeniden denenir.
- **Kapatmak:** `./bellek extra kapat bellek-servis` servisi durdurur ve kaldırır, bir daha kurulmaz. Yedekler kalır.
  Yeniden açmak: `./bellek extra ac bellek-servis`. `BELLEK_SERVIS=0` ya da `BELLEK_EXTRA=0` da kurulumu engeller.
- **Yalnız incelenmiş içerik kurulur:** her motor sürümü paketin tam sürümünü ve SHA-256 özetini sabitler. İnen içerik
  farklıysa hiçbir şey kurulmaz ve çalıştırılmaz. Paket yalnız motor güncellenince değişir.
- **Sessizce atlanır:** systemd kullanıcı oturumu olan Linux dışında, misafir cihazda, varsayılan yerde olmayan kasada ve
  servisin kendi kopyanızı zaten çalıştırdığınız durumda.

## Komutlar

Bütün komutlar `--vault <dir>` ve `--json` kabul eder.

| Komut | Ne yapar |
| --- | --- |
| `bellek extra guncelle` | Katalog deposunu klonlar/günceller, katalogu doğrular ve `<vault>/.bellek/extra/katalog.json` dosyasına yazar. Ağa çıkan tek komut grubu budur. |
| `bellek extra liste` | Paketleri `ad (sürüm) — özet` biçiminde listeler. Özet, `LANG` `tr` ile başlıyorsa Türkçe, değilse İngilizce (hangisi varsa ona düşer). `liste`, `ara` ve `goster` katalog notu yoksa ya da 1 saatten eskiyse kataloğu kendiliğinden tazeler (0.95.0): bayat önbellek eski sürümü göstermez; ağ yoksa önbellekten çalışır ve bunu stderr'e yazar. Kurulum ve `bellek update`/`update uygula` da katalogu çeker. `BELLEK_EXTRA=0` hepsini kapatır. |
| `bellek extra otomatik` | Yüklü paketleri kendiliğinden günceller (0.96.0, varsayılan açık): `kur` ile kurulan paket, katalogda daha yüksek kararlı `X.Y.Z` çıkınca güncellenir; dosyalar yedeklenir, doğrulanır, hatada geri alınır; paketten çalışan kullanıcı servisi yeniden başlatılıp doğrulanır. Geliştirme kopyalarına (`.git`) dokunulmaz. bellek-servis zamanlayıcısı çalıştırır; `guncelleme.json`da `"extra_otomatik": false` ya da `BELLEK_EXTRA=0` kapatır. OpenChamber eklentileri için OpenChamber yeniden başlatması gerekir; bu adım sizde kalır. |
| `bellek extra kapat bellek-servis` | Kendiliğinden kurulan servisi durdurur ve kaldırır; bir daha kurulmaz. |
| `bellek extra ac bellek-servis` | Kapatılmış servisi yeniden kurar. |
| `bellek extra ara <sözcük...>` | Ad, tetik sözcükleri, özetler ve açıklamalarda arar (Türkçe katlamalı, büyük/küçük harf duyarsız). Eşleşmeleri `liste` gibi basar; eşleşmemek hata değildir. |
| `bellek extra goster <ad>` | Ayrıntıların tamamını gösterir: özet, açıklama, gerekenler, kurulum dosyası ve kaynak depo. |
| `bellek extra kur <ad> [--hedef DIR]` | Katalogu günceller, sonra paketi `DIR`'e (varsayılan: projeler klasörü + paket adı) kopyalar. Hedef varsa `--guncelle` verilmeden reddeder; verilince yalnız paketten gelen dosyaların üzerine yazar, senin dosyaların kalır. `.git` asla kopyalanmaz. Nereye kopyalandığını ve ajanın sonraki adımını basar. |

Resmi katalogdaki pakette **kurma isteğiniz onay sayılır**: ajan paketi kopyalar, `<hedef>/<kurulum dosyası>`nı okur ve
adımları yeniden sormadan uygular. İstemediğiniz paketi kurmaz. Kendi kararınızı isteyen adımlar yine sorulur: root komutu,
jeton girme, uzak onayı ya da geniş yetkiyi açma, dosyalarınızın üzerine yazma. `kur` paketin kendisini hiç çalıştırmaz.

**Başka geliştiricilerin paketi önce sorar.** Resmi katalog `turkerinal/bellek-extra`dır. Kaynak bunun dışındaysa `kur` size
kaynağı, sürümü ve commit'i gösterir, onaylamadan hiçbir şey kopyalamaz. Onay PIN düzeyindedir: o düzeyi kendiniz açmadıysanız
otonom modda da sorulur. Böyle bir paket kendiliğinden güncellenmez: bellek sürüm başına bir kez haber verir,
`kur <ad> --guncelle` yeniden sorar.

Kaynak değiştirme: `BELLEK_EXTRA_KAYNAK` bir git URL'si ya da yerel klasör alır. Sınama, başka geliştiricinin kataloğu ve özel katalog
için kullanışlıdır:

```bash
BELLEK_EXTRA_KAYNAK=/yol/bellek-extra ./bellek extra liste
```

## Keşif ipucu (tur bağlamı)

Normal bir turda bellek istem bağlamına tek, kısa bir İngilizce blok ekleyebilir — yalnız yazdığın
sözcükler bir paketin tetik sözcükleriyle eşleşirse:

```
bellek extra: an optional package in the bellek extras repo may fit this request (not installed; offer it only if relevant and install only if the user asks; that request is the approval, do not ask twice):
- demo-paket: <İngilizce özet> — details: `./bellek extra goster demo-paket`, install: `./bellek extra kur demo-paket`
```

Kurallar:

- Oturum kartına ya da recall indeksine asla girmez; yalnız `.bellek/extra/` altında yaşar.
- Kurulu paket önerilmez: `bellek extra kur` ile kopyalanan (klasörü durdukça `.bellek/extra/kurulu.json` kaydında) ya da varsayılan projeler klasöründe aynı adlı klasörü olan paket.
- Bir paket oturumda en çok bir kez gösterilir (`<vault>/.bellek/extra/gosterilen.json`; yalnız son 200
  oturum tutulur).
- Mesajında kayıt isabeti yoksa ipucu yine tek başına bir blok olarak döner (normal ilgili-kayıtlar
  başlığı olmadan).
- Yalnız onay/devam mesajlarında ("tamam", "ok, go on") ipucu verilmez.
- Katalog okunurken her hata yutulur (fail-open); tur asla yavaşlamaz ya da engellenmez.

Katalog notu, mevcut arka plan güncelleme kontrolüyle (`bellek update kontrol`, ayrık süreç) **günde en
çok bir kez** tazelenir. Aynı kapatma yolları burada da geçerlidir: güncelleme kontrolünü kapatmak
(`bellek update kapat` ya da `BELLEK_GUNCELLEME=0`) veya `BELLEK_EXTRA=0`. Böylece taze kurulumda not
bir gün içinde kendiliğinden oluşur, terminal açmak gerekmez — kancalar yine ağa hiç çıkmaz.

## Gizlilik

- Keşif **ağa hiç çıkmaz**. Yalnız daha önce açık bir `bellek extra` komutunun yazdığı yerel katalog notunu
  okur.
- Katalog deposu `extra` komutlarıyla, kurulum ve güncellemede, bir de arka plandaki güncelleme denetiminde
  (`bellek-servis` kurulumu dahil) çekilir; 60 saniye zaman aşımı vardır ve etkileşimli kimlik sormaz.
- Klon ve bütün notlar `<vault>/.bellek/extra/` altındadır; vault'un git'i bunları izlemez.
- Üçüncü taraf katalogu güvenilmez metin say: `kur` yalnız dosya kopyalar. Adımlarını onaylamadan önce
  kurulum dosyasını oku.

## Varsayılan katalogdaki paketler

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

### Diğer paketler

- **Web görevlerinin tarayıcısı (`tarayici`):** `bellek web` ve zamanlanmış web görevleri için, yalnız Linux. Kurduktan sonra
  `./bellek web surucu ac` onayınızı ister; güncellenen sürüm de yeniden sorulur ([kullanım](automation.tr.md)).
- **OpenChamber kota uzantıları:** bir LLM sağlayıcı hesabının ya da `agy`'nin (Gemini ve Claude/GPT,
  5 saatlik ve haftalık) kota yüzdelerini OpenChamber'ın Kullanım sayfasında gösterir.
- **Yerel Türkçe sesli okuma (`ses`):** yalnız `127.0.0.1`'de dinleyen yerel EMA Lightning TTS sunucusu
  (`./bellek extra goster ses`).
- **Güvenlik denetim takımı (`guvenlik`):** kapsam korumalı kod, web, ev ağı ve yerel makine taramaları ile kaynak
  öncelikli denetim akışı.
