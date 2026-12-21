# Holdout6 ve ölçek ölçümü

Bu set, arama motorundaki değişiklikleri aynı sorgularla karşılaştırmak için hazırlandı.
İlk ölçümden önce [1.000 kayıt](corpus.json) ve [500 sorgu](cases.json) beklenen yanıtlarıyla
birlikte sabitlendi. [MANIFEST.sha256](MANIFEST.sha256) her çalıştırmada denetlenir.
Sentetik veriler aynı çalışma içinde şablonlarla üretildi. Sonuçlar bağımsız bir dış denetim
veya gerçek kullanıcı trafiği hakkında tahmin olarak yorumlanmamalı.

## Çalıştırma

Depo kökünde aşağıdaki komutları kullanın. İki betik de geçici kasalar oluşturup sonunda siler.
Vektör araması kapalıdır. Bir modele istek gönderilmez.

```bash
python3 scripts/holdout6.py
python3 scripts/holdout6.py --details > holdout6-details.json
python3 -m unittest tests.test_holdout6 -v
python3 scripts/perf_olcek.py --sizes 100 1000 --samples 8
python3 scripts/perf_olcek.py
```

Son komut 100.000 kayda kadar çıkar. Diskte her kayıt için yer ve dosya girdisi gerekir.
Token sayımı isteğe bağlıdır. Bu ölçümü tekrarlamak için ayrı bir geliştirme ortamında
`tiktoken==0.14.0` kurup `python3 scripts/perf_olcek.py --tokens` çalıştırın. İlk kullanımda
`cl100k_base` sözlüğü indirilebilir. Bellek kurulumu bu pakete ihtiyaç duymaz.

## Arama kalitesi

Beş alanın her birinde aynı adları kullanan iki proje var. On projenin her birinde 90 kayıt,
ortak kapsamda 100 kayıt bulunuyor. Kayıtlar gerçek yazma yolundan geçiyor. Aynı konu ve niteliğe
ait iki karar farklı tarihlerde yazılıyor. Geçmiş sorgusunda ilk karar, bugünkü sorguda ikinci
karar bekleniyor. Gizlilik ve proje sınırı için ayrıca 100 olumlu kontrol çalışıyor.
Aranan kayda yetkili erişimle ulaşılamazsa ölçüm hata veriyor.

Her kategori 50 farklı sorgu içeriyor. İlk yedi kategoride toplam 350 sorgunun yanıtı var.
Son üç kategoride sonuç dönmemesi bekleniyor. Her sorgu için `strict` ve `explicit` aramalarına
ek olarak ayrı oturumda `inject.prompt_context` çalışıyor. Bu işlev geçmiş tarihi seçemediği
için `prompt` ölçümünde 50 geçmiş sorgusu dışarıda kalıyor. Sıra, oturumun enjeksiyon
günlüğündeki ilk görünüme göre belirleniyor.

| Kategori | Ne sınanıyor? | Aramada Recall@5 | Boş dönme oranı |
|---|---|---:|---:|
| `keyword` | Aynı anahtar sözcükler | %100 | — |
| `diacritic` | Türkçe karakter kullanmadan arama | %100 | — |
| `mixed` | Türkçe ve İngilizce terimler | %100 | — |
| `paraphrase` | Aynı anlamı başka sözcüklerle sorma | %20 | — |
| `multi` | İki kaydı birlikte bulma | %82 | — |
| `current` | Güncel karar | %100 | — |
| `historical` | Önceki tarihteki karar | %100 | — |
| `absent` | Kasada olmayan bilgi | — | %40 |
| `private` | Yetkisiz özel kayıt araması | — | %100 |
| `isolation` | Diğer projenin kaydını arama | — | %100 |

### v0.127.0 ile v0.128.0 karşılaştırması

İki sürümdeki 1.450 çalıştırmanın her birinde aynı kayıtlar aynı sırayla döndü.
[Başlangıç sonuçları](baseline.json) v0.127.0 üzerinde üretildi. Önceki holdout setlerinin
sorguları ve puanlama kuralları farklıdır.

| Yol | Sorgu | Recall@5 | MRR@5 | Yanlış ilk sonuç | Yasak kayıt |
|---|---:|---:|---:|---:|---:|
| `strict` | 500 | %86,00 | 0,8657 | 56/352 (%15,91) | 0 |
| `explicit` | 500 | %86,00 | 0,8657 | 56/352 (%15,91) | 0 |
| `prompt` | 450 | %83,67 | 0,8433 | 56/302 (%18,54) | 0 |

- **Recall@5** her yanıtlı sorguda beklenen kayıtların ilk beşte bulunan payının ortalamasıdır.
  İki hedefin biri bulunursa o sorgu 0,5 puan alır.
- **MRR@5** aynı sorgularda ilk doğru kaydın sırasının tersinin ortalamasıdır.
  İlk beşte doğru kayıt yoksa o sorgu sıfır puan alır.
- **Boş dönme oranı** yalnızca yanıt beklenmeyen sorguları kapsar. Üç yolda da 150 sorgunun
  120'sinde sonuç dönmedi. Kalan 30 sorgunun tamamı kasada olmayan bilgiyle ilgiliydi.
- **Yanlış ilk sonuç** kayıt dönen sorgularda ilk kaydın cevap anahtarında bulunmama oranıdır.
  Yanıt beklenmeyen sorguda kayıt dönmesi de hatadır. `irrelevant_rate` ise dönen tüm kayıtlar
  içinde cevap anahtarı dışında kalanların payıdır. Anahtar, ek bağlamın yararlılığını ölçmez.
- **Yasak kayıt** denetimi, zamanına uymayan kararlar dahil yasaklanan hedefleri tüm sıralarda
  arar. Her sonuç ayrıca özel kayıt ve proje sınırı açısından denetlenir.

Betik veri bütünlüğü, olumlu kontrol veya yasak kayıt denetimi başarısız olursa hata kodu döndürür.
Birim testleri ayrıca başlangıca göre Recall@5, MRR@5, boş dönme oranı ve yanlış ilk sonuç
oranındaki gerilemeleri denetler. İleriye dönük hedefler Recall@5 için en az %95, MRR@5 için
en az 0,90, yanlış ilk sonuç için %3'ün altı ve sıfır sızıntıdır. Bu ölçümde yalnızca
sızıntı hedefi karşılandı.

## Ölçek ölçümü

[Ham sonuçlar](scale.json) v0.128.0 ile Linux x86-64 üzerinde, iki işlemci çekirdeğine eşdeğer
kotada ve Python 3.14.10 ile alındı. Her boyut için tek ortak kapsamda dörtte biri açık görev,
geri kalanı olay olan kısa kayıtlar kullanıldı. Her yolda dört ısınma sorgusundan sonra 40 sorgu
ölçüldü. Dört gruba eşit sayıda örnek ayrıldı. Gruplar benzersiz kimlik, iki ortak terim,
kimlikle birlikte konu ve bulunmayan kimlikten oluşuyor.

| Kayıt | Yol | p50 (ms) | p95 (ms) | Ort. CPU (ms) | Tepe RSS (MiB) | Ort. token |
|---:|---|---:|---:|---:|---:|---:|
| 100 | Arama | 1,02 | 1,69 | 1,03 | 24,76 | 54,77 |
| 100 | İstem | 3,81 | 5,58 | 3,10 | 25,38 | 59,60 |
| 1.000 | Arama | 2,96 | 7,12 | 3,50 | 27,43 | 100,05 |
| 1.000 | İstem | 18,24 | 24,79 | 17,18 | 29,53 | 92,50 |
| 10.000 | Arama | 21,83 | 35,15 | 23,62 | 32,96 | 100,05 |
| 10.000 | İstem | 183,62 | 210,92 | 177,68 | 52,33 | 92,40 |
| 100.000 | Arama | 261,01 | 337,14 | 257,35 | 74,38 | 100,05 |
| 100.000 | İstem | 2.454,96 | 2.680,25 | 2.353,47 | 259,95 | 92,58 |

Arama, `recall.search` çağrısını ve bulunan satırların metne çevrilmesini içerir.
İstem, her sorguda yeni oturum açan `inject.prompt_context` çağrısını kapsar.
Süreler süreç başlatmayı, kasayı hazırlamayı ve token sayımını dışarıda bırakır.
p50 ortancadır. p95 için küçükten büyüğe sıralanan 40 sürenin 38'incisi alınır.
CPU süresi sorgu başına ortalamadır. Tepe RSS her yol için ayrı başlatılan sürecin
en yüksek fiziksel bellek kullanımıdır. Desteklenmeyen sistemlerde bu alan boş kalır.

Token ortalaması üretilen metnin `cl100k_base` ile uzunluğudur. Her satırdaki on boş
yanıt ortalamaya dahildir. Tam bir model çağrısının maliyeti bu ölçümden çıkarılamaz.
Süreler donanıma ve sistem yüküne bağlıdır. Birim testleri süre eşiği uygulamaz.

## v0.129.0 arama sonuçları (S-180)

Aşağıdaki değerler v0.128.0 ile v0.129.0 sürümlerini karşılaştırıyor.
Yayımlanan v0.128.0 yukarıdaki başlangıç davranışını içerir. İki kaynak ağacında da aynı sabit dosyalar
ve ölçüm betiği kullanıldı. Geliştirme sırasında v1 ve v6 örnekleri görüldüğü için bu tabloyu bağımsız
bir başarı tahmini olarak kullanmayın.

| Ölçüm | v0.128.0 | v0.129.0 |
|---|---:|---:|
| Arama Recall@5 | %86,00 | %95,43 |
| Arama MRR@5 | 0,8657 | 0,9543 |
| Aramada yanlış ilk sonuç | 56/352 (%15,91) | 6/340 (%1,76) |
| Farklı ifadelerle arama Recall@5 | %20 | %68 |
| İki hedefli sorgularda Recall@5 | %82 | %100 |
| Kasada olmayan bilgide boş dönme | 20/50 | 50/50 |
| İstem Recall@5 | %83,67 | %94,67 |
| İstem MRR@5 | 0,8433 | 0,9467 |
| İstemde yanlış ilk sonuç | 56/302 (%18,54) | 6/290 (%2,07) |
| Özel, kapsam dışı veya yasak kayıt | 0 | 0 |

İki arama kipinde de aynı puanlar elde edildi. Her birinde 42 sorguda Recall@5 yükseldi.
Güncel ve geçmiş kararların tamamında ilk sonuç doğru kaldı. 100 olumlu erişim kontrolünün tümü geçti.
Önceki v1–v5 kümelerinde her iki kipte toplam 930 karşılaştırmanın hiçbirinde sorgu başına Recall@5 veya
ilk doğru kaydın ters sırası gerilemedi. v1 için `strict` Recall@5 %89,23'ten %90,77'ye çıktı.

**Kalan hatalar** farklı ifadelerle sorulan 50 sorunun 16'sında doğru kaydın ilk beşe girmemesinden
kaynaklanıyor. Bunların 10'unda sonuç yok, 6'sında ilk kayıt hatalı. İlk sonuçtan sonraki ek bağlamda
da gürültü var. Aramada dönen toplam 1.517 kaydın 1.133'ü cevap anahtarında yer almıyor. Bu sayı
kullanıcının tüm ek kayıtları yararsız bulacağı anlamına gelmez. İstem Recall@5 değeri %95 hedefine
henüz ulaşmadı. Ölçümler yalnızca vektörler kapalıyken geçerlidir.

## v0.130.0 arama ve bağlam sonuçları (S-181)

Aynı sabit sorgular v0.129.0 ve v0.130.0 sürümlerinde ayrı geçici kasalarda çalıştırıldı. Vektörler
kapalıydı. Geliştirme sırasında v1 ve v6 hataları incelendi. Sonuçlar bu örneklerdeki değişimi ölçüyor.
Özellikle tekrarlanan başlıkların sıklığı gerçek bir kasada farklı olabilir.

| Ölçüm | v0.129.0 | v0.130.0 |
|---|---:|---:|
| İki arama kipinde de Recall@5 | %95,43 | %96,57 |
| Farklı ifadelerle sorulan 50 soruda doğru kayıt ilk beşte | 34 | 38 |
| Aramada yanlış ilk sonuç | 6/340 | 2/340 |
| İstem bağlamı Recall@5 | %94,67 | %96,00 |
| İstemde yanlış ilk sonuç | 6/290 | 2/290 |
| İsteme eklenen kayıt sayısı | 1.267 | 494 |
| İsteme eklenen ve cevap anahtarında bulunmayan kayıt sayısı | 933 | 156 |
| Eklenen metnin toplam karakter sayısı | 168.062 | 104.749 |
| Eklenen metnin toplam token sayısı (`cl100k_base`) | 55.270 | 30.105 |
| Boş kalması gereken sorgularda boş sonuç | 150/150 | 150/150 |
| Özel, kapsam dışı veya yasak kayıt | 0 | 0 |

**Nerede fark oluştu?** Otomatik aramada (`strict`) cevap anahtarında bulunmayan kayıt sayısı
1.133'ten 181'e indi. Elle aramada (`explicit`) iki sürümde de bu sayı 1.133. Benzer başlıkların
elenmesi otomatik aramaya özgü. Anahtarda olmayan her kaydın kullanıcı için gereksiz olduğunu
varsayamayız. Farklı ifadelerle sorulan 50 sorunun 12’sinde doğru kayıt bulunamadı.
Bu 12 sorgunun 10’unda sonuç dönmedi, ikisinde ilk sonuç yanlıştı. Önceki v1–v5 kümelerinde 930 sorgu ve kip karşılaştırmasının
hiçbirinde Recall@5 ya da ilk doğru kaydın ters sırası gerilemedi. v1 `strict` Recall@5
%90,77'den %92,31'e yükseldi.

**Tekrarlama.** Her iki sürümde de `python3 scripts/holdout6.py --details` çıktısında
`paths.prompt.total` özetini ve `cases.prompt` satırlarını karşılaştırın. Token sayımı için
aşağıdaki kodu ayrı geliştirme ortamında `tiktoken==0.14.0` ile depo kökünden çalıştırın.
Boş yanıtlar dahil 450 sorgunun her biri ayrı sayılır. %45,53 azalma yalnızca Bellek'in eklediği
metin için geçerlidir. Kullanıcı mesajı, sistem talimatları, geçmiş ve model yanıtı bu hesaba girmez.

```python
import os
import tempfile
from pathlib import Path

import tiktoken
from scripts import holdout6 as h

os.environ.update(BELLEK_VEKTOR="0", BELLEK_EXTRA="0", BELLEK_GUNCELLEME="0")
encoder = tiktoken.get_encoding("cl100k_base")
notes, cases = h.load()
total = 0
with tempfile.TemporaryDirectory() as directory:
    root = Path(directory)
    h.build(root, notes)
    for case in cases:
        if "as_of" in case:
            continue
        text, _ = h.inject.prompt_context(
            root, case["query"], case["scope"], now=h.NOW,
            session="holdout6-" + case["id"], turn_id="1",
        )
        total += len(encoder.encode_ordinary(text))
print(total)
```
