# Komutlar, kayıt türleri ve sağlık

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

`bellek --help` günlük komutları, `bellek --help-all` bütün komutları, `bellek <komut> --help` seçenekleri gösterir.
Kasa klasöründe `./bellek …` olarak çalıştırın; `PATH`'te kuruluysa yalnız `bellek` de olur.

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
bellek update durum                                          # sürüm bildirimi: durum | kontrol | ac | kapat | uygula
bellek sync                                                  # şimdi senkronla: getir, birleştir, indeksle, gönder
bellek sync durum                                            # senkron ayarı: durum | otomatik | hedef
bellek rollback
bellek doctor && bellek status
bellek zamanla liste                                         # zamanlanmış ajan görevleri (docs/automation.tr.md)
bellek model                                                 # hafif/orta/güçlü işi hangi model yapar (docs/models.tr.md)
bellek web "SORU" --site example.com                         # yazdığınız sitelerde salt okunur web görevi
bellek web izle [ad|koşu] [--acma] [--json]                  # çalışan web işlerini salt okunur yerelde izle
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
- **`sync` ve `update`:** tek başına kasayı senkronlar ve motoru yeniler; bir işlem adıyla ayarları gösterir ya da
  değiştirir. Eski yazımlar `bellek senkron durum|otomatik|hedef` ve
  `bellek guncelleme durum|kontrol|ac|kapat|uygula` çalışmaya devam eder ve aynı onayları ister.
- **Güncelleme ve hatalar:** resmi depodaki yeni `vX.Y.Z` etiketi arka planda sormadan kurulur, duman testi başarısızsa geri alınır
  (kapatmak: `bellek update kapat`; elle: `./bellek update uygula`). İç hatalar yerelde kaydedilir;
  `bellek hata bildir <id>` kişisel bilgisiz bir issue taslağı basar. Ayrıntı:
  [docs/updates-and-errors.tr.md](updates-and-errors.tr.md).
