# Vektör araması (`bellek vektor`)

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

Sözcüksel arama başka sözcüklerle sorulan soruyu ("evcil hayvanımızın ismi" ↔ "kedimizin adı") kaçırır. `bellek setup`
yerel CPU vektör aramasını varsayılan olarak kurar (`--no-vektor` ile atlanabilir; çevrimdışında sözcüksel aramaya düşer),
ayrıca doğrudan da yönetilebilir:

```bash
./bellek vektor kur        # ~25 sn: ayrı sanal ortam (~232 MB) + model (~219 MB) ≈ 451 MB (0,44 GB) disk, CPU (`setup` varsayılanı)
./bellek vektor kur --gpu  # isteğe bağlı elle GPU (NVIDIA, CUDA 13); ~2,8 GB disk. CPU'ya dönmek: yeniden `kur`
./bellek vektor durum      # sunucu, cihaz (CPU/CUDA), kayıt sayısı, RAM
./bellek vektor kaldir     # her şeyi siler; motor sözcüksel aramaya döner
```

- **Model:** [embeddinggemma-300m](https://huggingface.co/onnx-community/embeddinggemma-300m-ONNX) q4 (ONNX), Google'ın
  [Gemma lisansıyla](https://ai.google.dev/gemma/terms). bellek modeli dağıtmaz; kurulum adımında sen indirirsin.
- **Kurulumda ağ:** ağı yalnız `vektor kur` (ve `setup`) kullanır. pip için `pypi.org` ve `files.pythonhosted.org`
  gerekir. Model `huggingface.co`'dan gelir; büyük dosyalar bir CDN adresine yönlendirilir (gözlenen:
  `us.aws.cdn.hf.co`; adres değişebilir). Kurulan `huggingface_hub`, mümkünse Xet aktarım protokolünü kullanır ve
  `cas-server.xethub.hf.co` adresine bağlanır. Güvenlik duvarı ya da vekil sunucu bu adresi engelliyorsa indirme hızlıca
  hata vermez, yeniden denemeye devam eder. Düz HTTPS ile indirmek için kurulumda Xet'i kapat:

  ```bash
  HF_HUB_DISABLE_XET=1 ./bellek vektor kur      # Windows: Git Bash'te aynı komut
  ```

  21.12.2026'da huggingface_hub 1.33.0 ve hf-xet 1.8.2 ile denendi: ayar açıkken model indirmesi yalnız `huggingface.co`
  ve `us.aws.cdn.hf.co` adreslerini kullandı; ayar yokken `cas-server.xethub.hf.co` adresine gitmeye çalıştı. Sunucu ağ
  kullanmadığı için ayar kurulumdan sonra hiçbir şeyi değiştirmez.
- **Neden her zaman CPU varsayılan (GPU kurulumda önerilmez):** GPU yalnız kazanç büyükse kurulumda önerilmeye değer.
  265 kayıtlı vault'ta ölçüm (RTX 3050 Laptop, 12 çekirdek, S-83):

  | | CPU (varsayılan) | GPU (`--gpu`, elle) |
  |---|---|---|
  | Sorgu gecikmesi (p50 / p95) | 16 / 28 ms | 13 / 14 ms |
  | Sorgu başına CPU zamanı | 72 ms (4 çekirdek) | 11 ms (1 çekirdek) |
  | Tüm kayıtları baştan gömme | 19 sn | 4,7 sn |
  | Getirme kalitesi (kör holdout v3) | temel çizgi | aynı (±1 vaka; kosinüs ≥ 0,9995) |
  | RAM | ~0,6 GB | ~1,06 GB + 350 MB VRAM |
  | Disk (sanal ortam + model) | ~0,44 GB (~451 MB: 232 MB venv + 219 MB model) | ~2,8 GB |

  3 ms sorgu hızlanması ve aynı getirme kalitesi, +0,46 GB RAM, +350 MB VRAM ve ~2,4 GB ek disk maliyetini herkes için
  karşılamadığı için `setup` GPU algılamaz ve kurulumda önermez. İsteyen sonradan elle `./bellek vektor kur --gpu`
  çalıştırabilir. CUDA açılamazsa (sürücü güncellemesi, kart yok) sunucu kendiliğinden CPU'ya düşer; `durum` bunu söyler.
- **Kaynak ve boşta kapanma:** sunucu oturum başında açılır, 120 dk boşta kalınca kapanır (boştayken CPU harcamaz). Geçici
  dizindeki (`/tmp`, `/var/tmp`, `/dev/shm`, `$TMPDIR`) vault deneme/test kasası sayılır: orada vektör araması
  `BELLEK_VEKTOR=1` olmadıkça kapalıdır, sunucusu 5 dk boşta kalınca kapanır.
- **Gizlilik:** model yalnız kurulumda indirilir; sunucu ağa çıkmaz, yalnız kullanıcıya özel unix soketinden konuşur.
  Vektörler türetilmiş veridir (`.index/vektor.db`), vault'a yazılmaz.
- **Etki (kör holdout v3):** kanca recall@5 0,58 → 0,75; `bellek recall` 0,70 → 0,87.
- Sunucu yoksa ya da geç kalırsa arama sözcüksel sonuçla devam eder. Kapatmak (ve `setup`'ı çevrimdışı tutmak) için
  `BELLEK_VEKTOR=0`.

## Bu sorguda vektör sunucusu yanıt verdi mi?

`./bellek recall "toplantı saati" --explain` çıktısındaki vektör durumuna bakın.
Sunucu hazır değilse Bellek aynı sorguyu bekletmeden sözcüksel sonuçları gösterir ve standart hata
akışına bir uyarı yazar. İlk açılışta `./bellek vektor durum` ile hazır olduğunu kontrol edip sorguyu tekrarlayın.

`--json` çıktısı, Python'daki `RecallResult` ve otomatik bağlam istatistikleri iki alan sunar.

| `vector_status` | `vector_fallback` | Anlamı |
| --- | --- | --- |
| `ok` | `false` | Sunucu eşleşme döndürdü. Kayıt zaten ilk sıralarda olabilir. |
| `empty` | `false` | Sunucu yanıt verdi ve eşik üstünde eşleşme bulamadı. |
| `disabled`, `as_of`, `skipped` | `false` | Vektör kapalı, geçmiş görünüm istendi veya arama atlandı. |
| `starting` | `true` | Sunucuyu bu sorgu başlattı ya da bu kasa için az önce başlatılan bir sunucu (ör. oturum açılış kancasının başlattığı) hâlâ hazırlanıyor. |
| `unavailable` | `true` | Sunucuya ulaşılamadı ve bu kasa için hazırlanan bir sunucu da yok. |
| `timeout`, `invalid_response` | `true` | Zaman aşımı oldu veya yanıt geçersizdi. |

`starting` için kanıt gerekir: son 60 saniyede yazılmış ve yaşayan bir `vektor serve` sürecini gösteren başlatma
kaydı; Linux'ta bu sürecin aynı kasaya hizmet ettiği de denetlenir. Tek başına yeni bir başlatma dosyası, ölmüş ya da
başka bir süreç veya daha eski bir kayıt `unavailable` verir.

Python'da `vector=True` kullanılsa bile cihazda veya kasada vektör kapalıysa sonuç `disabled` olur.
Sunucuya istek gönderilmez ve sayaç artmaz. Tek bir geçersiz eşleşme tüm vektör yanıtını geçersiz
kılar. Zaman aşımında Bellek ikinci bir sunucu başlatmaz.

Geri düşüşler `./bellek status --detay` çıktısında `vector_fallback` sayacına eklenir. Sayaç yalnızca
arama modunu ve nedeni kaydeder. Otomatik bağlama uyarı metni eklenmez.
Ölçümde yalnızca `ok` ve `empty` geçerli vektör yanıtıdır. `fixture.run_cases` bu ayrımı
`vector_status_counts` ve `vector_fallbacks` ile raporlar.

## GPU kullanmalı mıyım?

Varsayılan her zaman CPU'dur; hiçbir şey kendiliğinden GPU önermez.

Ölçülen kıyas (S-83, 265 kayıtlı vault, RTX 3050 Laptop, 12 çekirdek):

- **Kazanç:** sorgu gecikmesi `16→13 ms` (p50; p95 `28→14 ms`), sorgu başına CPU zamanı `72→11 ms` (CPU'da 4 çekirdek
  meşgul, GPU'da 1 çekirdek), tüm kayıtları baştan gömme `19→4,7 sn`, getirme kalitesi aynı (`±1` vaka, kör holdout v3;
  kosinüs ≥ `0,9995`).
- **Bedel:** RAM `0,6→1,06 GB`, `+350 MB VRAM`, disk `0,23→2,6 GB` sanal ortam (`~0,21 GB` modelle toplam `~0,44→2,8 GB`).

GPU önermeden önce tartılacak etkenler:

- **Boş VRAM ve diğer GPU işleri:** yerel LLM, oyun, video ya da işleme işleri VRAM kullanıyorsa yeterli boşluk kalmalı.
- **RAM boşluğu:** GPU kipi sunucu sıcakken (120 dk boşta kalana dek) ~0,46 GB daha fazla sistem RAM'i tutar.
- **Boş disk:** CUDA/cuDNN tekerlekleri için sanal ortamda ~2,4 GB ek disk gerekir (`0,23→2,6 GB` sanal ortam).
- **Dizüstü / pil:** ayrık GPU'su uyuyabilen bir dizüstünde modeli GPU'da tutmak pil harcar; masaüstü oturumu yüzünden
  dGPU'su zaten hiç uyumayan sistemde ölçülen boşta güç farkı yoktu (`6,17→6,18 W`).
- **Vault boyutu:** tam yeniden gömme süresi aktif kayıt sayısıyla büyür (265 kayıtta `19→4,7 sn`; büyük vault'ta kazanç artar).
- **CPU yükü:** makinenin işlemcisi ne kadar yoğun kullanılıyor (CPU kipi sorgu başına 4 çekirdeği kısa süre doldurur, GPU 11 ms CPU zamanı harcar).

**Varsayılan CPU olarak kalır.** GPU'yu yalnız bu denge kullanıcı için gerçekten değerliyse öner ve `./bellek vektor kur --gpu`
çalıştırmadan önce **mutlaka kullanıcıya sor**; kendi başına GPU'ya geçme.
