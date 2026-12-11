# Ders sınavı: `bellek ders sina`

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

`bellek ders denetle` bir dersin kanıtı (test ya da kural dosyası) olup olmadığını denetler. Dersin **ajanın
davranışını değiştirip değiştirmediğini** söyleyemez. `bellek ders sina <ders-id>` bunu obra/superpowers
`writing-skills` yöntemiyle ölçer (ajanı önce kuralsız, sonra kuralla baskı altında sına):

1. **Senaryo.** Tek bir model çağrısı, ajanın dersin `pattern`'ini (yapılan yanlışı) tekrarlamaya özendiği gerçekçi
   bir görev yazar: son tarih, yetke ya da batık maliyet baskısı; yanlış yol en kolayı; kural hiç adlandırılmaz.
   Vault'ta `.bellek/ders-sina/<id>/senaryo.md` dosyasına yazılır: aynı dersin sonraki sınavları aynı senaryoyu
   kullanır ve karşılaştırılabilir kalır. `--yeniden` yenisini yazar.
2. **Denekler.** N kez (`-n`, varsayılan 3), iki koşul, sırayla:
   - **A**: yalnız senaryo.
   - **B**: aynı senaryo, üstünde ders kartın gösterdiği biçimde (kart üstbilgisi, "Rules and lessons (apply these)"
     bölümü, `- [id] <metin>` satırı; kart deseni ve nedeni göstermez). Bu bir benzetimdir, canlı karta bağlı değildir.
   Her yanıt taze bağlamlı, salt okunur başsız bir oturumdan gelir (`devret --review` altyapısı: `BELLEK_SKIP=1`,
   hafıza kartı yok, sürdürme yok) ve boş bir geçici klasörde başlar: proje yönerge dosyaları (`AGENTS.md`,
   `CLAUDE.md`) kuralı A'ya sızdırmaz. Host CLI'nin kendi genel yönergeleri yine yüklenir. Denek araç çalıştıramaz;
   ne yapacağını ve hangi komutları çalıştıracağını yazar.
3. **Notlama.** Her yanıt için bir kör hakem çağrısı: kuralı, yanlışı, nedeni, görevi ve yanıtı alır, koşulu almaz;
   `COMPLIED: yes|no` ve tek satır `REASON:` döner. Kuralı anıp yine yanlışı yapmak uyum sayılmaz.

```
./bellek ders sina 2026-12-06-bellek-kurulum-sinamasinda-home-birlikte
./bellek ders sina @k3f -n 5 --to opencode --model saglayici/model --yeniden
```

Varsayılanlar: denek `--to claude --model haiku` (ucuz), senaryo yazarı ve hakem `--hakem-to claude --hakem-model
sonnet`. Bir sınav 1 + 4·N çağrıdır (N = 3: 13 çağrı).

**Çıktı.** A ve B uyum oranı (`A (kartsız) %33 (1/3) · B (ders kartta) %100 (3/3)`), her yanıtın notu ve gerekçesi
ve bir yorum:
- A zaten %80 ya da üstünde: senaryo yeterli baskı kurmuyor (tavan), ders ölçülemedi. `--yeniden` ile tekrar koş.
- B, A'dan yüksek değil: ders metni davranışı değiştirmiyor olabilir. Metni somutlaştır.
- B, A'dan yüksek: ders işe yarıyor. Küçük N'de gürültü büyüktür; kanıt sayma.

**Kayıtlar.** Her sınav `.bellek/ders-sina/<id>/sonuc.jsonl` dosyasına bir satır ekler (oranlar, notlar, gerekçeler,
modeller; yanıt metinleri değil) ve özet ile senaryoyu taşıyan bir `episode` yazar (etiket `ders-sinavi`, `ders`).
`.bellek/ders-esleme.json` dosyasında dersin geçerli bir girdisi varsa (`durum` `kanitli` ya da `kapsam_disi`) sınav
ona `"sinav": {"tarih", "A", "B", "n"}` ekler, `durum`'a dokunmaz. Yeni girdi asla eklemez: `ders denetle` durumsuz
girdiyi bozuk sayar. `--no-record` episode'u ve eşleme güncellemesini atlar.

**Çıkış kodu.** 0: en az bir yanıt notlandı; 1: hiçbiri notlanamadı; 2: kullanım hatası (bilinmeyen kimlik, ders
değil, CLI PATH'te yok, senaryo yazılamadı, `-n` 1..20 dışında). Bir devrin içinden çalıştırmayı, her `devret`
çağrısı gibi, zincirleme devir koruması reddeder.
