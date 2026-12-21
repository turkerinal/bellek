# Holdout v2: kör değerlendirme seti

Bu klasör `tests/holdout` (holdout v1) setinin yerine kullanılmak üzere hazırlanmış yeni bir kör settir.
Repodaki eski `tests/holdout2` klasörüyle karıştırılmamalıdır; ondan bağımsızdır.

## Neden

holdout v1 artık kör sayılmaz. v0.129 ve v0.130'daki son iki artış (0,892 → 0,908 → 0,923), yalnızca o
setin kaçırdığı sorgular için motora eklenen eşanlamlardan geldi. Bir setin hataları motora göre
düzeltildiğinde o set genellemeyi ölçmez.

## Nasıl ve ne zaman hazırlandı

- Tarih: 21.12.2026. Ölçülen sürüm: main `521c814` (v0.130.0).
- Yazar motorun iç kodunu görmedi: arama, sıralama, eşanlam ve eşanlam listeleri, tokenizer, puanlama kodu,
  holdout v1 ve Holdout6 sorguları ile CHANGELOG'daki recall ayar kayıtları okunmadı.
- Okunanlar yalnızca bir kullanıcının görebileceği şeylerdir: README kullanımı, `scripts/fixture_run.py`
  koşucusu ve `bellek/fixture.py` içindeki dosya biçimi (alan adları). Biçimin anlamı (supersede için
  `entity`/`attribute`, `scope` sınırı, `tags`) sette olmayan dört kayıtlık bir deneme korpusuyla doğrulandı.
- Kayıtlar ve sorgular elle, gerçek bir kullanıcının yazacağı gibi Türkçe ve İngilizce karışık yazıldı.
- Set, motor üzerinde ilk kez çalıştırılmadan önce donduruldu (`MANIFEST.sha256`). İlk kurulum, `lesson`
  kayıtlarında `pattern` alanı zorunlu olduğu için hiçbir sorgu koşmadan durdu; yalnız bu biçim alanı
  eklendi. Puan görüldükten sonra hiçbir kayıt ya da sorgu değiştirilmedi.
- `make.py` iki JSON dosyasını üretir: `python3 tests/holdout7/make.py tests/holdout7`.

## İçerik

95 kayıt (global + 3 proje: `mobil-uygulama`, `veri-hatti`, `ev-otomasyon`), 92 vaka, 14'ü negatif.

| Bant | n | Ne ölçer |
|---|---|---|
| exact | 6 | kayıttaki sözcüklerle doğrudan arama |
| paraphrase | 9 | aynı anlam, farklı söyleyiş |
| synonym | 9 | motorun bilmeyebileceği eşanlamlı sözcük |
| cross_lang | 9 | soru bir dilde, kayıt öbüründe |
| inflection | 7 | Türkçe çekim ekleri |
| diacritic | 6 | Türkçe karakter olmadan yazım |
| long_question | 7 | uzun doğal sorunun içindeki çok sözcüklü ifade |
| number_unit | 7 | sayı ve birim |
| tagged | 5 | sorgu sözcüğü yalnız yazarken verilen etikette |
| superseded | 6 | yeni değer gelmeli, eskisi gelmemeli |
| scope_leak | 6 | başka projenin kaydı sızmamalı, global kayıt görünmeli |
| distractor | 5 | benzer kayıt varken doğrusu önde olmalı |
| abstention | 10 | doğru yanıt yok, hiçbir şey dönmemeli |

## Çalıştırma

```bash
python3 scripts/fixture_run.py --no-manifest --cases tests/holdout7/cases.json --corpus tests/holdout7/corpus.json
cd tests/holdout7 && sha256sum -c MANIFEST.sha256
```

Vektör araması kapalı, mod `strict` (kanca yolu).

## Kullanım kuralı

Bu set ayar için kullanılmaz. Sorgularına bakılarak motora eşanlam, kural ya da eşik eklenmez; başarısız
vakalar tek tek düzeltilmez. Bu yapılırsa set kör olmaktan çıkar ve yerine yenisi yazılmalıdır. Bir
değişikliğin bu setteki etkisi yalnızca genel bir düzeltmenin yan sonucu olarak raporlanabilir.

## İlk ölçüm

Bkz. [`SONUC.md`](SONUC.md).
