# Holdout v2, vektör açık: v0.130.0 motoru (21.12.2026)

Aynı set, aynı motor kodu (`521c814`; dal `eval/holdout-v2-jmffx1`), mod `strict` (kanca yolu). Tek fark vektör
araması: `bellek vektor kur` ile CPU kurulumu (fastembed 0.9.1, onnxruntime 1.32.0, embeddinggemma-300m q4),
`BELLEK_VEKTOR=1`, `fixture.run_cases(..., vector=True)`. Vaka koşmadan önce sunucunun 95 kaydın hepsini
gömmesi beklendi (sunucu yokken arama sözcüksel kalır ve sonuç vektörsüz ölçümle aynı çıkar). İki geçiş aynı sonucu verdi.

| | recall@5 | MRR |
|---|---|---|
| Vektör kapalı ([`SONUC.md`](SONUC.md)) | 0,647 | 0,652 |
| **Vektör açık** | **0,832** | **0,837** |

## Bant ayrıntısı (tam bulunan vaka / n)

| Bant | Kapalı | Açık |
|---|---|---|
| cross_lang | 0/9 | 6/9 |
| paraphrase | 2/9 | 7/9 |
| synonym | 1/9 | 3/9 |
| inflection | 3/7 | 7/7 |
| tagged | 2/5 | 3/5 |
| long_question | 5/7 | 5/7 |
| abstention | 10/10 | 9/10 |
| exact, diacritic, number_unit, superseded, scope_leak, distractor | tam | tam |

## Notlar

- 14 negatif vakanın 13'ü yine boş döndü. Biri yanlış sonuç veriyor: "iOS minimum deployment target"
  (abstention) artık `mobil-uygulama` projesinin bir kaydını getiriyor. Başka projenin kaydı sızmadı.
- Bu tek gerileme dışında vektörsüz ölçümde geçen hiçbir vaka kaybedilmedi.
- Hâlâ kaçanlar: eşanlam (6/9 kaçıyor, ör. "kod düzenleyici", "ağ diski", "konteyner imajı"), 3 dil geçişi,
  2 başka söyleyiş, 2 uzun soru, 2 etiket vakası.
- Set ayar için kullanılmadı; motor kodu ve set değişmedi (`MANIFEST.sha256` geçerli).
