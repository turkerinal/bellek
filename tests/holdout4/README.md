# Holdout v4 — kör değerlendirme seti (2026-12-02)

v3 ile aynı yöntem, yeni ve bağımsız bir kişi/konu dünyası: Datça'da yaşayan, oğlu ve köpeği olan bir
kullanıcı; üç proje (kavak-crm, dere-mobil, liman-analitik). 106 not (69 fact, 13 preference, 10 task,
7 lesson, 5 decision, 2 procedure; 76 global + 30 proje), 100 vaka.

**Körlük beyanı:** v4 üretildikten sonra hiçbir vaka motor davranışına göre değiştirilmedi ve eşik
ayarı için kullanılmadı. Koşumdan sonra eşik duyarlılığı v4 üzerinde **yalnız öneri kanıtı** olarak
ölçüldü; bu yüzden v4 artık eşik seçimi için "yanmış" kümedir — seçilecek yeni eşik v5'te sınanmalıdır.

- `make.py`: v4'ü üretir (`corpus.json`, `corpus-etiketsiz.json`, `cases.json`).
  Etiketsiz korpus `tags` alanını taşımaz; `scope`, `entity/attribute`, `pattern/why_wrong`, `state/due`
  anlamsal içerik olduğu için kalır (v3 ile aynı kural).
- Bantlar: keyword 8, inflection 10, diacritic 8, english_term 8, phrase 8, paraphrase 30,
  scope_leak 10, superseded 8, abstention 10.

## Koşum — bellek 0.44.0, vektör sunucusu CUDA (cihaz: `cuda`)

`gomme-deneyi/olc_uctan_uca.py v4` (τ kanca 0,45 / CLI 0,35; vektör açık):

| küme | mod | yol | recall@5 | MRR | alakasız | boş-dönen | paraphrase | scope_leak | superseded | abstention |
|---|---|---|---|---|---|---|---|---|---|---|
| v4 | kanca (strict) | sözcük | 0,630 | 0,625 | 8 | 1/10 | 0,27 | 0,40 | 0,62 | 0,90 |
| v4 | kanca (strict) | vektör | **0,820** | 0,815 | 18 | 1/10 | 0,63 | 0,60 | 1,00 | 0,90 |
| v4 | CLI (explicit) | sözcük | 0,800 | 0,752 | 120 | 4/10 | 0,63 | 0,60 | 1,00 | 0,60 |
| v4 | CLI (explicit) | vektör | **0,880** | 0,794 | 153 | 5/10 | 0,87 | 0,80 | 1,00 | 0,50 |
| v4 etiketsiz | kanca | sözcük | 0,600 | 0,585 | 8 | 1/10 | 0,17 | 0,40 | 0,62 | 0,90 |
| v4 etiketsiz | kanca | vektör | 0,800 | 0,785 | 17 | 1/10 | 0,57 | 0,60 | 1,00 | 0,90 |
| v4 etiketsiz | CLI | sözcük | 0,730 | 0,705 | 110 | 4/10 | 0,40 | 0,60 | 1,00 | 0,60 |
| v4 etiketsiz | CLI | vektör | 0,840 | 0,766 | 151 | 6/10 | 0,77 | 0,80 | 1,00 | 0,40 |

Gecikme (vektör açık): kanca p50 10 ms / p95 16 ms; sözcüksel p50 1 ms. Sunucu hazır 3,4 sn,
RAM ~1,05 GB. `alakasız` = dönen 5 sonucun beklenen dışındaki sayısı (negatif vakalar hariç).

## Eşik duyarlılığı (yalnız öneri kanıtı; `gomme-deneyi/olc_esik_duyarlilik.py`)

v4, etiketli korpus, vektör açık:

| mod | τ | recall@5 | alakasız | boş-dönen | paraphrase | abstention |
|---|---|---|---|---|---|---|
| CLI | 0,35 (bugün) | 0,880 | 153 | 5/10 | 0,87 | 0,50 |
| CLI | 0,40 | 0,850 | 130 | 4/10 | 0,77 | 0,60 |
| CLI | 0,45 | 0,830 | 121 | 4/10 | 0,73 | 0,60 |
| CLI | 0,50 | 0,800 | 120 | 4/10 | 0,63 | 0,60 |
| kanca | 0,40 | 0,850 | 31 | 1/10 | 0,70 | 0,90 |
| kanca | 0,45 (bugün) | 0,820 | 18 | 1/10 | 0,63 | 0,90 |
| kanca | 0,50 | 0,740 | 10 | 1/10 | 0,43 | 0,90 |

## S-79 (v3) ile kıyas

| | v3 sözcük | v3 vektör | v4 sözcük | v4 vektör |
|---|---|---|---|---|
| kanca recall@5 | 0,58 | 0,75 (+0,17) | 0,63 | 0,82 (+0,19) |
| CLI recall@5 | 0,70 | 0,87 (+0,17) | 0,80 | 0,88 (+0,08) |
| CLI boş-dönen | 0,90 | 0,60 | 0,60 | 0,50 |

v4'ün sözcüksel tabanı v3'ten yüksek; kazanç kancada korunuyor (+0,19), CLI'da daralıyor (+0,08) ve CLI'da
bedel abstention'da görülüyor (0,60→0,50). Aynı hafta (2026-12-02) yapılan ikinci ölçüm aynı sonucu verdi.

## Yeniden koşum — bellek 0.49.0 (2026-12-03, CUDA)

Üç betik (`olc_uctan_uca.py`, `olc_esik_duyarlilik.py`, `olc_dokum.py`) motor 0.49.0 ile baştan koşuldu: bütün
recall@5, MRR, alakasız, boş-dönen ve bant değerleri 0.44.0 koşusuyla **birebir aynı**. Gecikme kanca p95 16→18 ms
(gürültü), sunucu RAM ~1,05→~1,00 GB. Sürümler arasındaki değişiklikler arama yolunu etkilemedi.

## Bilinen sınırlar

- v4 tek kişi dünyası; 100 vaka küçük, ±1 vaka ≈ ±0,01 recall.
- Sorgular doğal dile yakın yazıldı ama gerçek kullanıcı sorularından toplanmadı.
- Etiketsiz küme vektörün en büyük kazancını paraphrase'ta tutuyor (0,40→0,77 CLI).
