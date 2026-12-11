# Araştırma denetimi — bu tasarım neye dayanıyor, neyi reddetti

> **English note:** this document (research audit: what the design is based on and what it rejected) is kept in its original Turkish as a historical record. Current documentation: [README.md](../README.md).

`bellek`, ~60 belgelik bir ön araştırmanın (31 hafıza/ajan projesi raporu, sentez, düşünce
deneyleri, karar matrisi, spesifikasyon paketi) üzerine kuruldu. Araştırma daha zayıf bir modelle
yapıldığı için uygulamadan önce beş bağımsız denetimden geçirildi. Bu sayfa sonuçların özetidir.

## Sağlam bulunan ve alınanlar

- Markdown kaynak + atılabilir indeks; tek deterministik yazma yolu; zorunlu kaynak.
- Sistem tarafı enjeksiyon (sentetik kullanıcı mesajı sıkıştırmada kaybolur; sahada geri alındı).
- Sayaçlı fail-open, `policy_sha256`, boş kümenin hata sayılması.
- Uzunluk-bağımsız kapı / uzunluk-bağımlı sıralama ayrımı ve `|V| > 138` tuzağının matematiği.
- Aynı modelden ajanların onaylarının bağımsız kanıt sayılmaması (ρ≈0,85 → N_eff≈1,1 hesabı doğru).

## Hatalı ya da düzeltilmiş bulunanlar

| İddia | Sorun | Bu projede |
|---|---|---|
| `r_idf` korpus boyutundan bağımsızdır | Değil: her notta geçen terimin değeri N=35'te 0,257, N=10k'da 0,105 | tek terimde ek `df/N` kapısı (S-07) |
| "8 eşzamanlı yazmada 8'de 7 kayıp" | 1 kayıp (7/8 kaldı); flock ile bayat kilit korkusu da abartılı | tek yazar korundu, ölçüm dili düzeltildi |
| `LIMIT 200` aday tavanı | ORDER BY olmadan keyfi kesiyor | adaylar ortak terime göre sıralı (S-03) |
| Geçerlilik: "hiçbir aktif kayıt onu taşımıyor" | zincirde eski kaydı diriltir | S-04 |
| Korumalı yollar yalnız `write()`'ta | ajan dosya aracıyla aşar | `PreToolUse` kapısı (S-13) |
| `--authored-by user` güvenilir | modelin kendisi verebilir | yakalanan mesajla doğrulama (S-09) |
| Metin benzerliğiyle uzlaştırma "en değerli mekanizma" | aynı araştırmanın kendi verisinde 211 kayıtta 0 tetiklenme | çelişki yapısal anahtarla (`entity+attribute`) |
| MAST alt-mod yüzdeleri | toplamları tutmuyor (iki farklı kaynak karışmış) | kullanılmadı |
| Çeşitli dış benchmark sayıları | karşılaştırılamaz korpuslar, doğrulanamadı | kendi fixture + kör holdout |

## Kapsam dışı bırakılanlar

Telegram/kanal teslimatı, governance kabuğu, görev döngüsü/mailbox, HTTP hafıza proxy'si ve
token→kapsam yetkilendirmesi, vektör DB, LLM yargıç/panel, çoklu makine senkronu. Bunlar bir
*ajan platformunun* parçalarıdır; kişisel hafıza motorunun değil.

## Eksik bulunup eklenenler

Gizli bilgi reddi ve `<private>` ayıklama, görev kapama komutu, `as_of` zaman sorgusu,
`--explain`, mevcut vault'tan içe aktarma, soğuk başlangıç (`init`), manifestli yedek ve
kendi kırmızısını üretebilen kanarya.
