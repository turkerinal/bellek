# Kullanım istatistiği (`bellek istatistik`)

Gerçekte hangi modeli hangi akıl yürütme eforuyla kullandığınızı, kaç token harcadığınızı, hostun bildirdiği kota
havuzu doluluğunu ve modelin neden değiştiğini gösterir. Yerel, anonim; ek model çağrısı yok.

```bash
./bellek istatistik                    # son 30 gün, haftalık kırılım
./bellek istatistik --gun 7 --donem gun
./bellek istatistik --hepsi --json     # tümü, makine okunur
```

## Nasıl toplanır

Her tur sonunda kanca, hostun kendi yerel kaydından yalnız **önceki turdan beri** eklenen adımları okur (imleç
oturum durumunda; geçmiş yeniden taranmaz) ve `log/istatistik.jsonl` dosyasına gruplanmış satır ekler. Komut yalnız
bu dosyayı özetler.

| Host | Kaynak | Efor | Kota |
|---|---|---|---|
| Claude Code | `transcript_path` | yalnız açık `effort` alanı | limit retleri (pencere, sıfırlanma) |
| Codex | `transcript_path` | `turn_context` eforu | `rate_limits` primary/secondary yüzdesi |
| OpenCode 2 | yerel `opencode.db`, alt ajan oturumları köke bağlanır | model `variant` | Claude `rateLimit` pencereleri; limit hataları |
| agy | toplanmaz (kanca model bilgisi taşımaz) | | günlük tarama ([`bellek model`](models.tr.md)) |
| Hermes | toplanmaz | | |

## Kurallar

- **Çift sayım yok:** tek yanıtın akış parçaları bir kez sayılır; OpenCode `claude-agent`'ın Claude Agent SDK ile
  yaptığı çağrılar Claude Code dökümünde de görünür, yalnız OpenCode tarafında sayılır; bitmemiş arka plan alt ajan
  adımı bittiğinde bir kez sayılır.
- **Bilinmeyen bilinmiyor kalır:** efor alanı olmayan adım `?` olur (Claude'un varsayılan varyantı `medium`
  sayılmaz). Kota bildirmeyen hostlarda yalnız retler görünür.
- **Model değişim nedeni kanıt ister:** `kota` = önceki adımda limit hatası, `kota-olasi` = önceki havuz açık
  pencerede ≥%95, `hata` = başka hata, `elle` = açık model seçim olayı (OpenCode), `efor` = aynı model farklı efor,
  aksi hâlde `bilinmiyor`.
- **Havuz ve dönem ayrı:** satırlar havuz (`claude`, `openai`, `opencode-go`, …), model ve efora göre gruplanır;
  kota havuz ve pencere başına sıfırlanma zamanıyla gösterilir, kapanmış pencere işaretlenir.

## Mahremiyet

Sohbet metni, hata iletisi, hesap adı, e-posta ya da yol yazılmaz. Satırlarda host, özetlenmiş oturum anahtarı,
havuz, model kimliği, efor ve sayaçlar bulunur. Bilinen sağlayıcılar adıyla, kullanıcı tanımlı sağlayıcılar
`ozel-xxxxxx` takma adıyla (kasanın ilk commit'iyle HMAC) yazılır. Dosya gizli kasanın parçasıdır, diğer günlükler
gibi senkronlanır.

## Sınırlar

- Dökümü ayrı dosyada tutulan Claude Code alt ajanları alt ajan adımı olarak sayılmaz.
- Yeni döküm parçası 8 MiB'ı aşan tur atlanır (`atla` satırı yazılır).
- Özellik kurulmadan önceki turlar geriye dönük doldurulmaz; yalnız açık oturumun geçmişi ilk turunda okunur.
- `BELLEK_ISTATISTIK=0` ile kapanır; bellek'i kapatmış (opt-out) oturumlar kaydedilmez.
