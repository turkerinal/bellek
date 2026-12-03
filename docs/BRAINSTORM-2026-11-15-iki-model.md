# İki modelli beyin fırtınası — bellek geliştirme yol haritası notları

> **English note:** these are the original Turkish notes of a two-model brainstorming session (2026-11-15) on the roadmap, kept as a historical record. Current documentation: [README.md](../README.md).

Tarih: 2026-11-15 · Katılımcılar: Qwen (ana ajan, OpenChamber) + DeepSeek V4.1 Flash (yan ajan, üç tur)
Yöntem: önce her model bağımsız liste üretti; sonra karşılıklı şüpheci eleştiri, kör nokta taraması ve mutabakat turları. Kod iddiaları depoda doğrulandı (`visible_scopes`, `SECTIONS` rezerve payı, `SCHEMA_VERSION = 1`, `secretscan`, `injections`).

## Sistemde ölçülen somut veriler (oturum sırasında)

- recall sorgularının ~%23'ü boş dönüyor; `below_threshold` baskın elenme nedeni.
- Enjekte kart ~1934 öğe / 732k karakter uç üretim; bütçe karakter cinsinden, token değil.
- `export` var, geri `import` yok; `SCHEMA_VERSION = 1`, migration yok; D4 "kayıt silinmez" diyor, "unut" yok; yedek şifresiz.

## Nihai ortak liste (M1–M24)

Karar etiketleri: **ŞİMDİ** (≈3 ay) · **SONRA** · **BOMBA** (bugün karar verilmezse biriktirir). "Ölçüm kapısı": kabulü altın küme (M1) ölçümüne bağlı.

| # | Ad | Tür | Maliyet | Ölçüm kapısı | Karar | Risk / tuzak |
|---|---|---|---|---|---|---|
| M1 | Recall altın küme + boş sorgu otopsisi (`bellek eval recall`, ≥60 dondurulmuş gerçek sorgu→beklenen kayıt, recall@5 + boş oranı) | det | orta | kendisi kapı | ŞİMDİ | fixture gerçek dağılımı temsil etmez; dondurmadan önceki değişiklik kümayı kirletir |
| M2 | Etiket/entity registry + kök kör noktası raporu (`recall --kok`; takma ad normalizasyonu; `oturum`≡`session`) | det | düşük | evet (M1) | ŞİMDİ | registry elle bakım ister; aşırı normalizasyon anlam siler |
| M3 | Yakın-ıska açıklaması: `recall --acikla` — dönenler + elenen ilk 10 + elenme nedeni (eşik/bütçe/kapsam/dedup) | det | düşük | evet (M1) | ŞİMDİ | açıklama ikna edici ama yanlış olabilir; "neden" alanı denetlenmeli |
| M4 | İki katmanlı kart: rezerve global çekirdek + proje katmanı; ASSERT: proje kapsamlı kartta global tercih VE global ders bulunur | det | orta | evet (omitted/kart boyu) | ŞİMDİ | bütçe rekabeti; rezerve pay bugün test edilmemiş bir garanti |
| M5 | Karakter bütçesi + host/model başına ölçülmüş emniyet marjı tablosu (tam tokenizer yok) | det | düşük | evet (host ölçümü) | SONRA | marj bayatlar; tabloya ölçüm tarihi yazılmalı |
| M6 | Çelişki defteri: aynı entity/attribute'a çelişen değer → kart başına tek satır "açık çelişki", iki kaynak `show`da yan yana (M2 ön koşul) | det | düşük | evet (yanlış pozitif) | SONRA | yalnız entity/attribute ile sınırlı; serbest metin çelişkisi LLM ister |
| M7 | Yazma anında yakın-kopya uyarısı (tam no-op zaten var; eksik olan "yakın") | det | düşük | hayır | SONRA | uyarı yorgunluğu |
| M8 | Kart↔receipt tutarlılık denetimi ("karttaydı ama yanlış hatırladı" / "eksikti" denetimi; fayda skoru DEĞİL) | det | orta | evet (M1) | SONRA | fayda sinyali olmadan sıralamaya bağlamak K6 tuzağı ("çok hafıza"yı ödüllendirir) |
| M9 | Soğutma/TTL: türe göre soğuma takvimi, yalnız sıralama baskısı, silme yok | det | düşük | evet | BOMBA (vault bugün de şişiyor) | eski ama kritik kaydı gömebilir; M8'e bağlı |
| M10 | Oturumlar arası devir kartı + Last-Session taslağı ("şu andan beri ne değişti") | det | düşük | hayır | SONRA | elle yazımın nüansı kaybolur; taslak kalacak, ikame değil |
| M11 | Kaynak tazeleme turu: yazımda kaynak hash'i; `tazele` değişimi görüp dispute önerir (kanıt çürür, kayıt silinmez) | det | düşük | evet | SONRA | kaynak değişti ama iddia aynı → gürültü |
| M12 | Kimlik referanslarından backlink/bağ grafiği (Graf DB değil, indekste iki sütun) | det | düşük | hayır | SONRA | grafik DB'ye kayma |
| M13 | Host uyum matrisi + sözleşme fixture'ları; `doctor` üretir, elle yazılmaz; "bu hostta X YOK" sessiz eksik bırakmaz | det | orta | hayır | ŞİMDİ | matris bayatlar |
| M14 | Sıkıştırma (PreCompact) devamlılığı + "hatırlıyor mu" canary'si — yalnız kanca olan hostlar, kapsama matrisi şart | det | orta | evet (canlı) | SONRA | kancasız hostta sessiz ölü özellik birikmesi |
| M15 | Enjeksiyon taraması + karantina etiketi (içe aktarılan/girdi metinlerde talimat kalıpları, komut satırları; opsiyonel LLM ikinci katman) | det(+ops) | orta | evet (yanlış pozitif) | BOMBA (import biriktikçe) | meşru kaydı karantinaya alabilir |
| M16 | `bellek capture` iskeleti: şablon/makro + `--quote` doğrulama yardımı; KARAR sürtünmesi korunur | det | düşük | hayır | SONRA | kolaylık kaliteyi düşürür (yumuşak otomatik-yakalama tuzağı) |
| M17 | `status --trend` (7/30 gün, tek bayrak; ürünleştirilmez) | det | düşük | hayır | SONRA | ölçüm ürünü bakım borcudur |
| M18 | Ölçek + kaos/geri kazanım provası (10k sentetik vault; hook düşmesi, indeks bozulması, yarıda yazım) | det | orta | kendisi kanıt | SONRA | sentetik gerçekliği temsil etmez; senaryo bakımı |
| M19 | LLM'li gece önerileri — YALNIZ `proposals/`, kapı + insan onayı + policy_sha256 aynı | olası | yüksek | evet (M1 + kabul oranı) | SONRA | model sürümü kaliteyi kaydırır; kanonik yazma yolu değişmez |
| M20 | `bellek unut`: redaksiyon + tombstone + git geçmişi runbook'u (secretscan yazmayı zaten engelliyor; boşluk: desen dışı/import edilmiş sırlar, geri alma yokluğu, git+şifresiz yedek) | det | orta | hayır | ŞİMDİ | D4 ile açık gerilim — bilinçli, yazılı karar ister |
| M21 | `import --jsonl` + yuvarlanma provası; kapsam README'de "authored içerik" (host kurulumu geri getirme vaadi YOK, `doctor` yönlendirir) | det | düşük | evet (fuzz) | ŞİMDİ | kimlik çakışması; iki makine birleştirme kuralı ayrı karar |
| M22 | Vault şema sürüm kapısı ("vault too new") + migration iskeleti | det | orta | evet | ŞİMDİ | hatalı migration veri bozar; kapı migration'dan ÖNCE |
| M23 | Batırma noktaları sertleştirme: not metninin `devret`/`advise`/`gate` girdisi olduğu veri→eylem zincirine kaynak etiketi + insan kapısı | det | düşük | evet | BOMBA | aşırı engelleme normal kullanımı kilitler |
| M24 | Yedek/log gizliliği + saklama politikası (bir paragraf karar; şifreleme anahtar yönetimi SONRA) | det | orta | hayır | SONRA | anahtar yönetimi tek geliştiriciye yük |

## Elendiler (şüphecilik izi olarak kalır)

- **MCP sarmalayıcı** — 8 hostun kanca yükü çözülmüş; yeni yetki yüzeyi + sürüm titrekliği; tek geliştiriciye bakım > kazanç. İstisna: bir host kancayı bırakırsa `serve` üstüne ince CLI sarmalayıcı.
- **Hibrit gömme (embedding) recall + LLM sorgu anlama** — DONDIRULDU: M1+M2 tavanı ölçmeden açılmaz; açılırsa yalnız `.index` altında, yeniden üretilebilir, "vektör adayı" etiketli, ikincil.
- **Belge içe aktarma (md/pdf → taslak kayıt)** — `import-avenox` + `backfill` var; gövde büyür, kaynak denetimi zayıflar.
- **Otomatik her-mesaj yakalama** — düşük sinyalli kaynaksız yığın; `injection_echo` + çelişki patlar; sistemin değeri "az ve seçilmiş" kayıtta.
- **Ajanın gece kendi notlarını düzenlemesi** — D3 (kaynak) / D14 (yerinde düzenleme yok) tam bunu engellemek için var; LLM yalnız `proposals/` üretir.
- **Bulut senkronu, daemon, ayrı grafik DB, hafıza-skoru oyunlaştırması** — mevcut darboğazı çözmez.

## İlk 5 + kabul kriterleri (DoD)

1. **M21 taşınabilirlik** (M1 dondurmasıyla paralel, sıralı değil) — `export | import` sonrası `doctor` YEŞİL, `card` bayt-eşit (ts hariç), `canary` 8/8; 200 kayıtlık fuzz'da kimlik çakışması yok; kapsam README'de "authored".
2. **M1 altın küme** — ≥60 gerçek sorgu donduruldu (hash commit'te), `bellek eval recall` recall@5 + boş oranı basıyor; iki sıralayıcı aynı kümede kıyaslanabiliyor.
3. **M2 registry + kök** — `oturum` ve `session` aynı sorguda aynı kaydı getiriyor (test); `doctor` sapma listesi boş; `recall --kok` tablosu var.
4. **M4 iki katmanlı kart** — proje kapsamlı kartta global tercih VE global ders ASSERT'i yeşil; `omitted_budget` düşüyor; kart ≤ bütçe.
5. **M3 yakın-ıska** — `--acikla` dönen/elenen/neden tablosu; muhasebe değişmezi (`candidates = returned+omitted`) her koşuda tutuyor.

(M20 altıncı sırada, M4 ile paralel — ikisi de "sessiz kayıp" sınıfı.)

## İki modelin birlikte gördüğü, tek başına görülemeyen 3 şey

1. **Mekanik ölçülüyor, fayda ölçülmüyor** — 600+ test değişmezleri kanıtlıyor ama "doğru hatırladı mı" hiçbir yerde ölçülmüyor; %23 boş oran bu boşluğun semptomu.
2. **En büyük risk retrieval değil, geri dönüşsüzlük** — `import` yok + "unut" yok + şema kapısız: üçü ayrı ayrı makul, birlikte "yanlış giden hiçbir şey düzeltilemez" demek.
3. **Veri→eylem zincisi** — kartın "veri, talimat değil" ilkesi ile AGENTS.md'nin `devret`/`advise` çağırma yönlendirmesi aynı bağlamda yaşıyor; nottaki metin bu komutların girdisi olursa ilke fiilen kırılıyor (M23).

## GÜNCELLEME (aynı gün) — üç modelli red-team: GLM-5.3 katıldı

Üçüncü model ailesi (GLM-5.3, hesap A) listeyi KAYNAK KODDA doğrulayarak red-team'ledi; DeepSeek (hesap B) cevap turunda 13 itirazın 12'sini kabul etti. GLM'in kod iddiaları Qwen tarafından grep'le doğrulandı: `recall --explain` ZATEN VAR (cli.py:1115), `card_budget_chars=4500` sınıfı BASLANGIC/fixture:budget, `log/` 2026-11-12'de başlıyor, S-05/S-07 gerçek kararlar.

**İki modelli listenin düzeltilen yanlışları (kanıta dayalı):**
- "%23 boş sorgu" 3-4 günlük kriz-haftası örneğiydi (0.7.5→0.12.0 haftası), kalıcı gerçek değil; eşik/sabitler hiç süpürülmemişti → **N1** doğmadan altın küme dondurulamaz.
- **M3 (yakın-ıska) %80 hazırda var** (`--explain` + `omitted_*` sayaçları) → M1 içine eridi, elendi.
- **M21 DoD'u fiziksel olarak imkânsızdı**: `export` yalnız notes/ dolaşıyor, kart pinned/ üretiyor → DoD: `export --all` notes + pinned + policy.json + task'ları kapsamalı.
- **M4 "iki katman" mimarisi gereksiz**: S-05 global'i zaten her kapsamdan görünür kılıyor → yalnız ASSERT + rezerve-pay düğmesi.
- **M13 yayın-kapılı iş** (yabancıya hizmet, sahibin canary 8/8'i var) → GitHub yayınına bağlandı.
- **M7 ölçülmüş sıfır tetikleme öncesiyle** (benzer mekanizma 0/211) → önce çakışma oranı ölçülür.
- **M17 silindi**; M18 kaldı (gerekçe değişti: 10k ölçek değil, 4 sn'lik KANCA BÜTÇESİ borcu).
- **M19, night.py'nin "model çağırmaz" sözleşmesini kırıyor** → ayrı sözleşme-değişikliği kararı + kabul-oranı kill-kriteri + model-emeklilik notu.
- Altın küme etiketleri elle değil **receipt'lerden** (gerçekten tüketilen kayıt) türetilir + "doğru-boş" sınıfı eklenir; S-07 gereği eval **çürüme politikası** M1'in parçasıdır.

**Yeni maddeler:**
- **N1 [det, ŞİMDİ] — boş-oran otopsisi + eşik süpürmesi**: ≥30 günlük pencerede boşlar "yazılmamış" vs "kaçırılmış" olarak ayrılır; `g_single`/eşik gerçek sorgularla süpürülür. Kalibrasyon hatasıysa "sözlüksel tavan" tartışması daha başlamadan biter.
- **N2 [det, ŞİMDİ] — kapı yorgunluğu bütçesi**: M6/M7/M15/M19/M20'nin insan kararları tek günlük-kapasiteli digest kuyruğundan geçer; kaynak-bazlı kabul/yok-say defteri; hassasiyeti düşük kaynak otomatik susturulur. Konsensüs beş kapı ekleyip sıfır kapasite ekliyordu — setin en iyi bulgusu.
- **L — yayın-hazırlığı kapısı**: GitHub yayını kararı gelince M13/M15/M24 + M20/M21 yayın gereksinimine dönüşür; yayın ertelenirse yol haritasını rehin almaz (Qwen hükmü: koşullu kapı, kalıcı blokör değil).

## Güncellenmiş nihai sıralama (üç modelin mutabakatı) — İlk 6

1. **M22 şema sürüm kapısı** — ~20 satır; yeni şemalı vault'u eski motor YAZMAZ, "vault too new" ile reddeder; migration iskeleti + test.
2. **N1 boş-oran otopsisi + eşik süpürmesi** — ≥30 gün pencere; boşlar ikiye ayrılır; N1 bitmeden hiçbir altın küme dondurulmaz.
3. **M21 export/import yuvarlak-dönüşü** — `export --all` notes+pinned+policy+task; 200 kayıt fuzz, kimlik çakışması yok; README kapsamı "authored" + "host kurulumu yeniden çalıştırılmalı".
4. **M1 receipt-türevli altın küme + doğru-boş sınıfı** — elle etiket yok; çürüme/tazelme politikası dahil; `--explain` bunun içinde.
5. **M20 unut: redaksiyon + tombstone + git runbook** — `bellek unut <id> --neden`; doktor taranmamış eski kayıtları raporlar; M24'ün saklama-paragrafı ile birlikte.
6. **N2 kapı yorgunluğu bütçesi** — tek günlük digest + kabul/yok-say defteri + otomatik susturma.

**Taşınan ŞİMDİ:** M4-ASSERT+rezerve-pay düğmesi · M2 registry+kök (N1'i besler) · M24-paragraf (M20 ile).
**SONRA:** M5, M6, M7 (ölçüm sonrası), M8, M10, M11, M12, M14, M16, M18, M19 (sözleşme kararıyla), M23, M24-kalanı, L (yayın kapısına bağlı), M13 (yayınla).
**BOMBA:** M9, M15, M23. **ELENDİ:** M3→M1, M17, M7-ölçümsüz, MCP, hibrit embedding (M1+N1 kanıtına dek), belge içe aktarma, otomatik yakalama, gece öz-düzenleme.

**Üç modelli çevrimin net kazancı:** iki model "neyin inşa edileceğini" tartışıyordu; üçüncüsü listeyi "doğru olan ne"ye çevirdi — ilk beşin üçü yanlış olguya (3 günlük örnek, hazır özellik, imkânsız DoD) dayanıyordu. Artan anlaşmazlık (insana devredilir): M21 mi M1 mi önce (geri-dönüşsüzlük ölçümden önce mi) ve L yayınının kapı ağırlığı — yayın kararı kullanıcıyındır.

## GÜNCELLEME 2 — Opus 5.5 denetim turu (nihai hüküm)

Claude Opus 5.5 (claude-agent/opus) tüm listeyi dosya:satır kanıtıyla denetledi; Qwen bağımsız grep'le doğruladı (`index.py:588-596` rebuild yalnız `injections` koruyor; `cli.py:233-256` receipt kayıt kimliği SAKLAMIYOR; `tests/holdout/README.md` mevcut: 94 not/65 vaka/recall@5 0,8923 + kirlenme beyanı; `log/*.jsonl` git'te izli; `shellgate.py:45-46` filter-branch/filter-repo kapalı; `hosts/devir.py` + `cli.py:886` çocuk-CLI çıktısı episode olarak notes'a yazılıyor; DB sayıları birebir: injections 1955 satır, recall_log 90 satır). Kullanıcı hükmü: Opus'un düzeltmeleri esastır.

**Kuklanan olgu hataları:**
- "Kart 1934 öğe / 732k karakter" YANLIŞ — o rakımlar kümülatif `injections` tablosu (1955 satır / 64 oturum); tek kart en fazla 4500 karakter. İstatistik listeden düşürüldü.
- "%23 boş" değil: gerçek örnek **25 saatte 90 sorgu, 21 boş (%23'ü)**, 18 oturum — ve `recall_log` her rebuild'de SİLİNİYOR; "≥30 gün pencere" mevcut telemetriyle fiziken imkânsız; kaydedilen sorgu, kullanıcı prompt'unun ilk 500 karakteri (gizlilik kararını gerektirir).
- **Altın küme için receipt yolu İMKÂNSIZ**: receipt yalnız özet + dosya/URL ref saklıyor, tüketilen kayıt kimliği yok. En yakın sinyal `injections` = gösterileni bilir, kullanılanı bilmez.
- **Altın küme zaten kısmen var**: kör holdout v1 (94 not, 65 vaka) mevcut ve README kendi kirlenme beyanıyla kör v2 istiyor — M1 "sıfırdan set" değil, **holdout v2** olmalı.
- **M23'ün yönü tersti**: not metni `devret`'e girmiyor; asıl halka ters — çocuk CLI çıktısı episode olarak notes'a yazılıyor (`hosts/devir.py` → `cli.py:886`), kartın "son oturumlar" bölümünden sonraki oturumlara enjekte ediliyor (canlı vault'ta 26 tool-kaynaklı episode). M15 bununla birleşti. Ayrı gerçek: `advise` not metnini dış API'ye gönderir (veri makine dışına çıkar eylem riski değil).
- **M20'nin D4 ile gerilimi sanıldığından derin**: D14 de çarpıyor — redakte notun baytları değişince provenance hash'i kaydı "tallanmış" sayıp indeksten düşürüyor (`index.py:398-400`); motor git geçmişini aklamıyor, shellgate `filter-repo`'yu ajan tarafında kilitli tutuyor. "Unut", geçmişi yazmazsa kaydı yalnız GİZLER: `.git`'te, klonlarda, yedeklerde kalır. Önce DECISIONS.md kararı (insan terminali istisnası + tombstone'un yeni kayıt olduğu + hash yönetimi), sonra kod.
- **M21 erkendi**: vault git deposu; aynı yol klon = restore. `import` yalnız makine taşınmasında lazım ve "kaynaklar makine arasında nasıl seyahat eder" (mutlak yol → `missing` sorunu) kararı önce. DoD'daki "import sonrası doctor YEŞİL" bu kararsız karşılanamaz → LATER'a indirildi.
- **N2 inşaat değil TASARIM KURALI**: kapı bekleyen beş özellik (M6/M7/M15/M19/M20) henüz yok; kural "her yeni insan kapısı tek ortak digest'ten geçer" + kabuk-kapısı yanlış-pozitifleri de hassasiyet defterine sayılır (denetim sırasında salt-okunur `git remote -v` yazım sayılarak engellendi — kanıtlı yanlış pozitif).
- **M9 BOMBA değil**: 158 not + 4500 karakter kart — "vault şişiyor" iddiası veriyle desteklenmiyor; LATER.
- **İki-makine hikâyesi hiç yok**: kilit yalnız yerel `flock`; git denetimi ataları olmayan commit tabanını tahribat sayıyor — başka makineden pull **tahribat alarmı çaktırır**; `log/*.jsonl` merge çakışması üretir. Birleşim planı ayrı karar.
- **Gizlilik**: `log/` git izinde ve mutlak yol + oturum kimliği taşıyor; devir episode'ları çocuk CLI çıktısının tamamını notuyor — M20/M24 bunları kapsamalı.
- Kart bayatlama riski DÜŞÜK bulundu: hook yakalama sonrası kartı yeniden kuruyor, hata halinde kartsız açılıyor (bayat kart değil) — M14'ün gerekçesi zayıfladı.

**Opus'un nihai ilk 6'sı (Qwen doğrulamasıyla kabul):**
1. **N0 (YENİ) — kalıcı recall telemetrisi**: `recall_log` rebuild'den sonra kalsın; sorgu metni yerine hash+terim+reason, ham metin yalnız kullanıcı onayıyla. N1 ve M1'in ön koşulu; geciken her gün veri kaybı.
2. **M22 [DoD değişti]**: yalnız yazmayı reddetmek yetmez (tetikleyici gerçek senaryo `bellek rollback`); nota şema damgası + okuyucu tarafı karantina ("yeni şema" doktor'da görünür, tallanlanmış sayılmaz, düşmez) + yazma reddi.
3. **M4-ASSERT [terfi]**: kart bütçesine bölüm-payı ve global tercih/ders baskısı kuran testler — kart üründür, bugün tek test dokunuyor, birkaç saatlik iş.
4. **M20-karar [yalnız belge]**: DECISIONS.md S-maddesi (D4/D14 istisnası, tombstone yeni kayıttır, git geçmişi çıplak gerçeği) — kod insan kararından sonra.
5. **N1 [zamanlama değişti]**: N0'ın 2-4 haftası birikince; boşlar "hiç yazılmamış" vs "kaçırılmış"; her süpürme sonucu N etiketiyle (S-07).
6. **M1 [kaynak değişti]**: kör **holdout v2** + doğru-boş sınıfı; adaylar `injections`'dan, etiketler insan onaylı; receipt-türevli DEĞİL.

**ŞİMDİ:** M2 registry · M24 tek paragraf saklama kuralı (log yolları + devir gövdeleri dahil).
**SONRA:** M21 (makine-taşınma kararı sonrası) · M5, M6, M7 (ölçüm sonrası), M8, M10, M11, M12, M14 (gerekçe zayıfladı), M16, M18 (deponun kendi borç listesiyle birleştirilecek: DECISIONS 10k p95, host bütçeleri, Windows kilidi, compaction kanaryası), M19 (night.py sözleşme kararıyla), M13, L · M9 (BOMBA'dan indi).
**BOMBA:** M23 (yeni hedefi: çocuk-CLI→episode→kart halkası; bu episode'lara kartta "LLM çıktısı" işareti ya da yalnız başlık satırı; M15 birleşti).
**ELENDİ:** önceki set duruyor + "732k kart" istatistiği.

**Kullanıcı kararı gereken 6 soru (Opus listesi, Qwen onaylı):**
1. Gerçek prompt metinleri uzun vadeli saklanabilir mi (N0 gizlilik)?
2. "Unut" git geçmişini insan terminalinden mi yazsın, yoksa yalnız gizlesin mi? Uzak klon/yedek kopyası var mı?
3. Vault birden çok makinede kullanılacak mı? (M21 + birleşim planını belirler.)
4. GitHub yayını olacak mı? (L kapısının ağırlığı.)
5. `night.py` model çağırmaya izni verilsin mi? (M19.)
6. "LLM'ler notes/'a yazmaz" değişmezi mi, devir episode'larının tool-kaynaklı kaydı mı kazanacak? (Bugün fiilen ikincisi işliyor.)

## Genel ilkeler (sohbetin süzüldüğü yer)

- Her olasılıksal özellik: yalnız ikincil + etiketli aday + altın küme kanıtı + deterministik yedeği; kanonik `notes/`'a hiçbir LLM çıktısı doğrudan yazmaz.
- Ölçüm araçlarından en fazla ikisi ilk 10'da kalır; ölçüm ikinci ürüne dönüşürse yanlış öncelik.
- Şu anki darboğaz eşanlamlı tavanı: registry (M2) + kök raporu gölgede hibrit katman açma tartışması kanıtsızdır.

## DURUM — 0.13.0 (2026-11-15)

Kullanıcı kararı gerektirmeyen maddeler uygulandı ve test edildi (612 → 632 test):
- **N0** kalıcı recall telemetrisi → S-54 (ham prompt varsayılan kapalı; açmak = soru 1'in cevabı).
- **M22** şema damgası + okuyucu karantinası + yazma reddi → S-55.
- **M4-ASSERT** baskı testleri → S-56; iki gerçek açık bulundu ve kapatıldı (proje kartında global tercih/ders
  düşüyordu; kırpma tek öğeli bölümü boşaltıyordu).

Bekleyenler: **M20** (soru 2'ye bağlı DECISIONS kararı), **N1** (N0 verisi 2-4 hafta birikince), **M1** (holdout v2,
N1 sonrası), **M2** registry ve **M24** saklama paragrafı (M20 ile birlikte).
