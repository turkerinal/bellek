# Sesli okuma (isteğe bağlı): Türkçe için EMA Lightning

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

OpenChamber cevapları sesli okuyabilir (Ayarlar → Ses). Türkçe için bellek'in önerdiği yöntem, yerelde çalışan
[EMA Lightning](https://huggingface.co/canberkkkkkk/ema-lightning) sunucusudur; kullanıcı bir seslendirme isterse ajan
da bunu önerir (yerleşik `bellek-ses` skill'i). Bulut anahtarı gerekmez, metin makineden çıkmaz.

```bash
./bellek ses kur      # ~0,5 GB iner (CPU torch + model), ayrı sanal ortam, root yok; systemd --user servisi (ema-tts.service)
./bellek ses durum    # kurulu mu, çalışıyor mu, OpenChamber'a girilecek 4 alan
./bellek ses kaldir   # servisi, sanal ortamı ve ayarı siler
```

`kur` sonunda yazdığı alanları OpenChamber → Ayarlar → Ses'e **elle** girersin (oynatma ayarı arayüzün tarayıcı
deposundadır, dosyadan yazılamaz): Sağlayıcı **Özel (OpenAI uyumlu)**, Sunucu URL `http://127.0.0.1:8890/v1`,
TTS modeli `ema-lightning`, Ses `ema`. Sunucu standart `POST /v1/audio/speech` ucunu (mp3/wav, `speed` 0,25–4) sunar; bu
makinedeki başka istemciler de kullanabilir. Yalnız `127.0.0.1` dinler.

- **Neden bu model:** 8,6M parametre, Apache-2.0, tek Türkçe ses. Freya-TR-Eval'de kelime hata oranı %1,04 (bağımsız
  yeniden ölçüm; model kartında %0,92), doğallık UTMOS 3,30. Eşdeğer küçük rakip Antalia-2 Mini (7,6M; WER %1,09,
  UTMOS 3,18) CPU'da biraz hızlı, ama ölçümleri kendi sahibinin sayfasından; bağımsız ölçüm bulunamadı. Daha doğal
  ses (Trendyol-TTS, UTMOS 3,82) 2,38B parametreli ve gerçek zamanda ancak GPU'da çalışır.
- **Bedel (bu makine, CPU):** model ayrı bir çalışan süreçte çalışır ve ~0,36 GB RAM tutar (asıl yük PyTorch; model
  dosyası 34 MB); her zaman dinleyen sunucunun kendisi ~25 MB'ta kalır. Çalışan ilk ses isteğinde açılır, 2 saat istek
  gelmezse kapatılır ve ~0,36 GB sisteme geri verilir; sonraki istek onu yeniden açar, yanıtlar ve 2 saatlik süre baştan
  başlar. Soğuk açılıştan sonraki ilk istek ~3–3,6 sn sürer (torch + model yükleme), sıcak istek 0,9 sn'lik sesi ~0,3 sn'de
  üretir (RTF ~0,07). Boştayken CPU kullanılmaz. `--idle-minutes` süreyi değiştirir (0 = hiç kapatma). `bellek ses durum`
  modelin o an RAM'de olup olmadığını söyler.
- **Sınırlar:** tek ses, klonlama ve duygu yok, yalnız Türkçe (yabancı sözcükler Türkçe yazım kuralıyla okunur). Sayı,
  tarih ve tutar metin normalleştiriciyle okunur; bankacılık, sağlık, hukuk gibi metinleri yayınlamadan önce dinle.
  Üretilen sesin yapay zekâ ürünü olduğunu dinleyiciye söyle (model kartının sorumlu kullanım koşulu).
- Aynı adlı (`ema-tts.service`) elle kurulmuş bir servis varsa `kur` onun birim dosyasının üstüne yazar; `kaldir` ise
  yalnız bellek'in kurduğu birim dosyası varsa servise dokunur.
- **Telaffuz düzeltmeleri:** sunucu, metni EMA'nın metin normalleştiricisine (normalizer-tr) vermeden önce düzeltir.
  Yerleşik küçük sözlük `MB`/`KB`/`TB`'yi okutur, `GPU`/`CPU`/`GitHub`/`Wi-Fi`'yi İngilizce okunuşuyla söyletir;
  `3. kat`, `12. taksiti`, `2. kez` gibi noktalı sayıları yalnız kapalı bir isim listesinden biri izlerse sıra sayısı
  okutur (`2026. yıl`, `Sonuç 3.` değişmez). normalizer-tr 0.9.0 bu sıra sayılarını kendisi okuduğu için kurulu sürüm
  0.9.0 ya da yeniyse yerel sıra kuralı atlanır; `bellek ses kur` eski bir ses ortamını yükseltir. Kendi kelimelerini `~/.config/bellek/ses-sozluk.json` dosyasına yaz:
  `{"kelimeler": {"OpenChamber": "opın çeymbır", "GPU": "GPU"}}`. Dosya değişince sunucu yeniden başlatılmadan okunur;
  büyük harfli kısaltmalar (`GPU`) yalnız aynı yazımla, diğerleri büyük/küçük harf fark etmeden eşleşir; kesmeli ek
  korunur (`GPU'yu` → `ci pi yu'yu`); bir yerleşik kaydı kapatmak için kelimeyi kendisine eşle. Bozuk dosya sesi
  engellemez, yalnız sunucu günlüğüne yazılır.
