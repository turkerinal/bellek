# Holdout v1 — bağımsız değerlendirme seti

Motorun kaynak koduna ve `tests/fixtures/` setine **bakmayan** ayrı bir ajan tarafından
(yalnız kayıt biçimi ve genel davranış tarifiyle) yazıldı: 94 not, 65 vaka, 9 bant.

| Koşum | recall@5 | MRR | Not |
|---|---|---|---|
| İlk (kör) | 0,8462 | 0,8462 | inflection 0,71 · paraphrase 0,22 |
| Sabit noktalı kök budama + fiil ekleri sonrası | 0,8923 | 0,8923 | inflection 1,00 · paraphrase 0,33 |
| v0.129.0 | 0,9077 | 0,9077 | english_term vakası geçti |
| v0.130.0 (v0.131.0'da aynı) | 0,9231 | 0,9231 | bir paraphrase vakası daha geçti |

**Kirlenme beyanı:** motor yazarı bu setin 3 başarısız vakasına baktı (h08, h11, h28) ve
genel kök budama düzeltmesi yaptı; vakaya özel kod yoktur (statik test bunu arar). Bu nedenle
set artık tam kör değildir. Tarafsız ölçüm için yeni bir holdout (v2) üretilmeli ve motor
yazarına gösterilmeden koşulmalıdır.

**Geliştirmede kullanım (v0.129.0 ve v0.130.0):** bu sürümlerdeki iki artışı, setin daha önce
kaçırdığı iki sorguya karşılık gelen eşanlam grupları sağladı: "bütçe, budget" (v0.129.0) ve "yazı tipi, yazı karakteri,
font, typeface" (v0.130.0). Gruplar genel yazıldı, vakaya özel kod yok; ama vakalar bilindiği için bu artışlar yeni
sorgulara genellemenin kanıtı değildir. 0,923, bilinen vakalarda gerileme olup olmadığını gösteren bir geliştirme
puanıdır. Genellemeyi ölçmek için motor yazarının görmediği, sürüm dondurulduktan sonra koşulan yeni bir kör set gerekir.

Bilinen sınır: `paraphrase` bandı sözcüksel motorun yapısal sınırıdır (eşanlamlı/çapraz dil).
Karşılığı yazma anında `--tag` eşanlamlıları; bu sette etiket yoktur, etkisi ölçülmedi.

    python3 scripts/fixture_run.py --no-manifest --corpus tests/holdout/corpus.json --cases tests/holdout/cases.json
