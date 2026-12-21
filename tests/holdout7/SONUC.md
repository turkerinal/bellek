# Holdout v2 ilk ölçüm: v0.130.0 (main `521c814`, 21.12.2026)

Vektör araması kapalı. Ana sonuç `strict` moddur (kanca yolu, `fixture_run.py` varsayılanı).

| Set | n | recall@5 | MRR |
|---|---|---|---|
| holdout v1 (`tests/holdout`) | 65 | 0,923 | 0,923 |
| **holdout v2, strict** | 92 | **0,647** | **0,652** |
| holdout v2, explicit (bilgi için) | 92 | 0,745 | 0,723 |

## Bant ayrıntısı (strict)

| Bant | n | recall@5 |
|---|---|---|
| exact | 6 | 1,00 |
| diacritic | 6 | 1,00 |
| number_unit | 7 | 1,00 |
| superseded | 6 | 1,00 |
| scope_leak | 6 | 1,00 |
| distractor | 5 | 1,00 |
| abstention | 10 | 1,00 |
| long_question | 7 | 0,71 |
| inflection | 7 | 0,43 |
| tagged | 5 | 0,40 |
| paraphrase | 9 | 0,22 |
| synonym | 9 | 0,17 |
| cross_lang | 9 | 0,00 |

## Ne başarısız oluyor

- **Dil geçişi (0/9):** İngilizce sorgu Türkçe kayda hiç ulaşmıyor ("what Linux distro is on my main laptop",
  "battery charge threshold"). Tersi de: "PR description'da ne görmek istiyor" → "PR açıklamalarında".
- **Eşanlam ve başka söyleyiş (3/18):** sorgu kayıttaki sözcüklerden yalnız birini paylaşınca strict kapı
  boş dönüyor ("kod düzenleyici" → Neovim, "ağ diski" → NAS, "konteyner imajı" → Docker).
- **Türkçe ekler (3/7):** "yedeklerimin", "sertifikamın", "kameraların", "bildirimlerin" gibi iyelik ve
  çoğul ekli biçimler kökle eşleşmiyor.
- **Etiketler (2/5 strict, 5/5 explicit):** etiketteki tek sözcük bulunuyor ama sorgudaki ikinci sözcük
  kayıtta olmadığı için strict kapı geçilmiyor.
- **Uzun sorular (5/7):** İngilizce uzun soru ve kayıttaki sözcükleri kullanmayan soru kaçıyor.

Güçlü yanlar: hiç yanlış sonuç dönmedi. Negatif ve kapsam vakalarının hepsi doğru, eski kayıt yeni kaydın
önüne geçmedi, sayı ve birim aramaları tam.

`explicit` modda recall artıyor ama bedeli var: 14 negatif vakanın 6'sında konu dışı global kayıtlar
dönüyor (ör. "iOS minimum deployment target" → Android SDK kaydı). Başka projenin kaydı hiçbir modda sızmadı.
