# Ölçüm (dürüst)

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

| Set | Kim yazdı | n | recall@5 | MRR |
|---|---|---|---|---|
| `tests/fixtures` (19 bant, donmuş + SHA-256) | motor yazarı | 57 | 1,000 | 1,000 |
| `tests/holdout` v1 (9 bant) | motoru görmeyen ayrı ajan | 65 | 0,923 | 0,923 |

Holdout v1 artık kör değil. Başarısız sorguları geliştirme sırasında incelendi. 0,892 (v0.128.0) → 0,908 (v0.129.0) →
0,923 (v0.130.0) artışı, daha önce başarısız olan iki sorgusuna karşılık gelen iki eşanlam grubundan geldi ("bütçe,
budget" ve "yazı tipi, font, typeface"). 0,923'ü yeni sorgular için bir tahmin olarak değil, bilinen vakalardaki
gerilemeyi gösteren bir geliştirme puanı olarak oku. Genellemeyi, sürüm dondurulduktan sonra yazılan kör setler ölçer.

Kendi setindeki 1,0 tek başına kanıt değildir; her eşik için **öldürücü test** vardır (eşiği bozunca ilgili bant
kırmızıya dönmek zorunda) ve kör bir holdout koşulmuştur. Salt sözcüksel modda eşanlamlı (`paraphrase`) bandı
**0,44**'tür — sözcüksel aramanın yapısal sınırı. Yazma anında `--tag` eşanlamlıları ve varsayılan yerel CPU vektör
araması (`bellek vektor`, kör testte kanca recall@5 0,58 → 0,75) bu açığı kapatır; CPU her zaman varsayılandır (isteğe
bağlı elle GPU: `./bellek vektor kur --gpu`). Ayrıntı: [`tests/holdout/README.md`](../tests/holdout/README.md) ve
[docs/vector-search.tr.md](vector-search.tr.md).

[Holdout6](../tests/holdout6/README.md), 1.000 sentetik kayıt üzerinde 500 sorgu içeriyor. Vektörler kapalıyken
v0.130.0, yanıtı bilinen 350 sorguda **%96,57 Recall@5** ve **0,9657 MRR@5** elde etti. Yanıt beklenmeyen
150 sorgunun tamamında boş döndü. Bellek'in 450 isteme eklediği bağlam, cl100k_base ile ölçüldüğünde
v0.129.0'a göre %45,53 daha az token kullandı. Örnekler geliştirme sırasında incelendi. Raporda
v0.128.0 ile 100.000 kayda kadar yapılan ölçek ölçümleri de yer alıyor.

Canlı host kanaryası (Claude Code, araçlar kapalı, tek tur): vault'a yazılan, eğitim verisinde olamayacak bir kelime
modelin cevabında göründü — enjeksiyonun gerçekten sistem tarafına ulaştığını doğruluyor.
