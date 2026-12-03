# Holdout v3 — kör değerlendirme seti (2026-11-17, S-78)

v2 ile aynı yöntem, yeni yazar oturumları: korpus yazarı (DeepSeek, A hesabı) 110 not + yazma anı etiketleri;
sorgu yazarı (DeepSeek, ayrı B hesabı) yalnız etiketsiz korpusu görerek 100 vaka. İkisi de motor kodunu, önceki
setleri ve S-78 eşanlam sözlüğünü görmedi. Mekanik denetim: 1 paraphrase vakası notla "son" kökünü paylaşıyor.

**Körlük beyanı:** motor yazarı başarısız vakaların hiçbirine bakmadı. Bakıldığında burada yazılmalıdır.

İlk koşum (bellek 0.25.2, avenoxbeyin V3; `kiyas/holdout_iki_motor.py`), etiketli korpus:

| | bellek kanca | bellek CLI | avenox kanca | avenox CLI |
|---|---|---|---|---|
| recall@5 | 0,58 | 0,70 | 0,58 | 0,71 |
| paraphrase | 0,07 | 0,17 | 0,00 | 0,23 |
| scope_leak | 0,40 | 0,70 | 0,40 | 0,70 |

S-78 eşanlam sözlüğü (dal `esanlam-deneme`) bu sette: kanca 0,58→0,59, CLI 0,70→0,71 — etkisiz.
