# Kararlar ve sapmalar

> **English note:** this is the project's design-decision log (decisions and deviations, referenced in the code and changelog as S-xx), kept in its original Turkish as a historical record. Current documentation: [README.md](../README.md); release notes: [CHANGELOG.md](../CHANGELOG.md).

Bu proje, beş yıllık tek-geliştirici bakımı hedefleyen bir spesifikasyon paketinden
(değişmezler D1–D14, arıza şekilleri A1–A10, kabul özellikleri Ö1–Ö10) türetildi. Bu dosya
uyulan değişmezleri, **sapmaları** ve her sapmanın gerekçesini ve onu kıracak testi listeler.
Sessiz sapma yoktur: burada yazmayan her davranış spesifikasyona uyar.

## Değişmezler → test eşlemesi

| # | Değişmez | Test |
|---|---|---|
| D1 | Tek yazar, kilit yarışı açık hata | `test_vault.ParallelWrite` |
| D2 | Yazma yolunda ağ/model yok | `test_gate_static.Static.test_no_network_in_core` |
| D3 | Her kaydın kaynağı var | `test_vault.Integrity.test_no_source_rejected`, `test_file_quote_must_exist` |
| D4 | Kanıt çürür, kayıt silinmez | `test_source_missing_keeps_record_lowers_score`, `stale` bandı |
| D5 | Sistem tarafı, bütçeli enjeksiyon | `test_recall_inject.Injection`, canlı kanarya |
| D6 | Sığmayan işaretlenir | `Accounting.test_invariant_every_query` |
| D7 | Kapı fail-closed | `test_gate_static.Gate` |
| D8 | Fail-open yalnız görünür | `test_fail_open_counts`, `test_broad_except_only_with_counter_marker` |
| D9 | Her karar `policy_sha256` | `Gate.test_replay_same_hash_same_decision` |
| D10 | Kendi enjeksiyonunu geri yazmaz | `test_injection_echo_rejected`, `injection_echo` bandı |
| D11 | Host çekirdeğe girmez | `Static.test_core_does_not_import_hosts` |
| D12 | Ölçülemeyen eşik yok | `Static.test_constants_have_reference` + `test_fixture` öldürücü testleri |
| D13 | Türetilmiş hiçbir şey yazılmaz | `CrashMatrix.test_index_deleted_rebuilds_same` |
| D14 | Authored kayıt yerinde düzenlenmez | `test_supersede_never_touches_old_file`, `test_write_path_never_opens_notes_for_write`, `test_coverage.CodexApplyPatch`, `test_tamper` |

## Sapmalar

Biçim: **S-n. Başlık** — ne, neden, öldürücü test (bu seçim yanlışsa ne görülür).

**S-01. Süreç kapıları.** Paket "önce tasarla, iki onay kapısı, sonra yeni oturumda kodla" der.
Kullanıcı 2026-11-12'de işin tek seferde, otomatik yapılmasını açıkça istedi; kapılar bu kararla
kaldırıldı. Telafi: bu dosya (sapma listesi), her değişmezin testi ve kör holdout.

**S-02. JSON frontmatter.** YAML yerine `---` çitleri arasında JSON. JSON, YAML'ın alt kümesidir
(Obsidian açar); stdlib ile ayrıştırılır, tip belirsizliği yoktur, `sort_keys` ile bayt-deterministiktir.
*Öldürücü:* bir YAML okuyucusu dosyayı açamıyorsa seçim yanlıştır.

**S-03. FTS5 yerine ters terim tablosu.** Adaylar `terms(id, term)` B-ağacından, ortak terim
sayısına göre **sıralı** gelir. FTS5'in `rank`'i zaten kullanılmıyordu; `LIMIT 200`'ün sırasız
kesmesi denetimde kayıplı bulundu. *Öldürücü:* 10k notta `recall_p95_ms > 150` ise FTS5'e dönülür.

**S-04. Süpersede zinciri diriltmez.** Spesifikasyonun "hiçbir *aktif* kayıt onu taşımıyor"
cümlesi A←B←C zincirinde A'yı diriltirdi (B aktif değil). Kural: A'yı geçersiz kılan kayıt
*disputed değilse* A geçersizdir; B'nin yanlış bulunması (dispute) A'yı diriltir, B'nin
yenilenmesi diriltmez. *Test:* `test_chain_does_not_revive`, `test_dispute_revives_previous`.

**S-05. `global` kapsam.** `global` kayıtlar her projeden görünür (kullanıcı kimliği, genel
tercihler); `lesson.applies_to` bir projeyi içeriyorsa o projede de görünür. Proje→proje sızma yok.

**S-06. Yazma indeksi hemen günceller.** Spesifikasyon "yazma indeksi beklemez" der; tek kaydın
indekslenmesi milisaniyedir ve yazılan bilginin aynı turda bulunmasını sağlar. Başarısızlık yazmayı
geri almaz, `index_fail` + `failopen_total` sayılır; `catch_up` tamamlar.

**S-07. Tek terimde ek df kapısı.** `r_idf` korpus boyutundan bağımsız **değildir**: her notta
geçen terimin `r_idf`'i N=40'ta 0,249 (> `g_single`=0,20), N=10k'da 0,105. Küçük vault'ta tek
kelimelik sorgu her şeyi döndürürdü. Ek kural: tek terimli sorguda `df/N ≤ 0,60`.
*Öldürücü:* `test_kill_single_term_common`.

**S-08. Kaynak durumu alıntıdan.** `fresh` = alıntı kaynakta duruyor, `stale` = dosya var alıntı
yok, `missing` = dosya yok. Dosya hash'i her düzenlemede değiştiği için çürümeyi aşırı raporlardı.

**S-09. `authored_by=user` doğrulaması.** Bayrağı model de verebilir. Geçer: alıntı, kancanın
yakaladığı bir kullanıcı mesajında birebir varsa ya da komut etkileşimli terminalden (insan)
çalıştıysa. Aksi `user_unverified`.

**S-10. Sınırlı yeniden deneme.** Kilit yarışında anında `exit 75` turun hafızasını kaybettirir.
`write_retry`: 8 deneme, üstel geri çekilme; tükenince yine `LockBusy`/exit 75. Kuyruk yok.

**S-11. Yazma garantisi kancada.** Hatırlatıcı prompt değil makine kapısı: `Stop` (dosya
düzenlendi, kayıt yok) bir kez `decision: block`; `SessionEnd`'de hâlâ yoksa deterministik
`episode` (`authored_by=hook`, değişen dosyalar). LLM özeti yok (D2).

**S-12. Kanarya spot kontrolleri üç durumlu.** `True/False/None`. Vault'ta o türden kayıt yoksa
kontrol *uygulanamaz* (`None`): boş küme geçti sayılmaz (A2) ama kaldı da sayılmaz. Yeşil için
başarısız 0 ve uygulanabilir ≥ 3 (iki motor davranışı + en az bir veri kontrolü).

**S-13. `PreToolUse` kapısı.** Korumalı yollar yalnız `write()` içinde değil, ajanın dosya
araçlarında da korunur (`notes/**`, `policy.json`, `AGENTS.md`, host ayarları...). `bash` ile
yazma bu kapıdan geçmez; bu bilinen sınırdır ve README'de yazılıdır.

**S-14. İsim boost'u yapısal alanlardan.** `id` slug'ı metinden türediği için isim boost'una
dahil edilince her eşleşen kayıt aynı boost'u alıyordu (ölü boost). Öldürücü test yakaladı.
Boost'lar `boost_unit`=0,01 ile `r_idf` ölçeğine getirilir (+0,10 isim, +0,25 vadesi gelmiş görev,
−0,50 kapalı görev).

**S-15. Sabit noktalı kök budama + fiil ekleri.** Sabit iki tur, aynı kelimenin ekli biçimlerini
farklı köklere indiriyordu (`sertifikaların`→`sertifika`, `sertifikaları`→`sertifik`). Kör holdout
gösterdi; düzeltme geneldir, vakaya özel değildir.

**S-16. `rebuild` enjeksiyon geçmişini korur.** Aksi hâlde indeks yeniden kurulunca yankı
koruması (D10) 24 saat boyunca kör kalıyordu. Test bunu yakaladı.

**S-17. Gizli bilgi reddi.** Maskeleyip yazmak yerine kayıt reddedilir (`secret_detected`).

**S-18. Gece turu `archive_duplicate`.** Yinelenen kayıt (Jaccard ≥ 0,80, PROVISIONAL) için
otomatik eylem arşivdir: geri alınabilir (`bellek restore`), içerik birleştirmez. `merge` insan
onayı ister ve yalnız etkileşimli terminalde onaylanır. Çelişki (`entity+attribute` çakışması)
asla otomatik çözülmez; `doctor` listeler.

**S-19. Hostlar.** Claude Code, Codex, OpenCode, Kiro. Gemini/Antigravity, OMP, Hermes yok:
yüzeyleri bu sürümde doğrulanmadı ve doğrulanmamış yüzey "çalışıyor" sayılmaz.

**S-20. Dört eksen.** `external_comm`, `payment`, `destructive` için canlı çağıran yok; `decide()`
varsayılan `deny` ve birim testiyle sınanır. `policy` ekseni korumalı yollar için canlıdır.

**S-21. Önceki tasarımlardan alınmayanlar.** Sentetik kullanıcı mesajıyla enjeksiyon (sahada
geri alındı), "≥2 ajan onayı" kapısı (aynı modelden ajanların hataları ilişkili; bağımsız kanıt
kanalı sayılmaz — bunun yerine `agent` alanı ve `recall --isolate`), HTTP hafıza proxy'si,
`kind=procedure` yasağı (skill üretimi için gerekli).

**S-22. İçerik özeti `supersedes`'i içermez.** Otomatik süpersede aynı iddianın ikinci yazımını
"farklı içerik" yapıyordu; yinelenen kayıt oluşuyordu.

**S-23. Serbest belgeler (`doc`).** Vault'taki yönetilmeyen Markdown (Obsidian notları,
`pinned/` profil dosyaları) aranabilir ama **authored hafıza değildir**: insan ve ajan serbestçe
düzenler, D14 kapsamı dışındadır, değişince (mtime+boyut) yeniden indekslenir. Böylece
"Vault'unu olduğu gibi kullan" deneyimi korunur; değişmezlik yalnız `notes/`'tadır.

**S-24. İki recall modu.** Kanca yolu sıkı (çok terimde iki ayırt edici ortak terim); elle sorgu
(`bellek recall`) sorgunun nadir tek terimini de kabul eder. Otomatik bağlamda yanlış pozitif
kirliliktir, elle sorguda kaçırılan kayıt daha pahalıdır. *Öldürücü:* `test_kill_explicit_threshold`.

**S-25. Ayırt edici terim kapısı.** Kapı yalnız `df ≤ max(0,60·N, 3)` olan terimleri sayar. Her
notta geçen iki-üç kelime `Σr_idf ≥ g_multi`'yi geçebiliyordu (denetim bulgusu, fixture x04 yakaladı).

**S-26. Taşınabilir kurulum.** Motor vault'a gömülür (`.bellek/motor/`, dış projedeki
`.claude/scripts/` deseni). Claude Code ve OpenCode göreli yolla çalışır. Codex/Kiro/Antigravity
yüzeyleri proje kökü değişkeni vermediği için kancaları, çalışma klasöründen yukarı
`.bellek-vault` arayan tek satırlık bir `python3 -c` önyükleyicisidir (0.4.2'den beri; önce mutlak
yoldu ve taşınınca eski vault'a yazabiliyordu). Vault bulunmazsa sessiz çıkar. Varsayım: host,
kancayı çalışma alanı içinde bir klasörde koşar; Codex'te canlı doğrulandı, Kiro/Antigravity'de
yalnız sözleşme testli. *Öldürücü:* `tests.test_adapters.Portability`.

**S-27. Tercihler vault'ta.** `prefs.json` vault'a yazılır (çoklu makinede aynı mod). dış proje
makineye yazar; tercih makineye özgü olacaksa `BELLEK_SKIP=1` ya da `manuel` mod kullanılır.

**S-28. Antigravity adaptörü doğrulanmamıştır.** Biçim dış belgelerden; host kurulu
olmadığı için canlı kanarya koşulmadı. Doğrulanana kadar "çalışıyor" sayılmaz. *(S-90 ile aşıldı: agy 1.5.14'te canlı doğrulandı, adaptör baştan yazıldı.)*

**S-29. Pi/OMP/Hermes adaptörleri sözleşme testli.** Hostlar bu makinede kurulu değil (Hermes
çalışan bir Telegram geçidi; ona eklenti bağlamak dışa dönük değişiklik olduğundan kullanıcıya
bırakıldı). Adaptör dosyaları Node/Python altında host API'sinin belgelenmiş biçimiyle koşulur;
canlı kanarya koşulana kadar "canlı doğrulandı" sayılmaz.

**S-30. Başlık alanı ağırlığı.** Mutlak +0,15 boost uzunluk cezasını yenemiyordu (title_salience
bandı kırmızı); çarpımsal alan ağırlığı (`title_weight`=1,0: başlıktaki terimin r_idf'i iki kez
sayılır) ölçekten bağımsızdır. Bu değişiklik dış benchmark'ın zayıf kategorisi
görüldükten sonra yapıldı; o setteki MRR artık kör ölçüm değildir. *Öldürücü:* `test_kill_title_boost`.

**S-31. Bütçe 4.500/3.500.** Canlı vault'ta 3.000'lik kart, sabit Core belgesinin hitap satırını
kesiyordu. Kart + recall toplamı 8.000'de kaldı (ilk istemde kartı ve recall'u birleştiren
hostlar için tavan pazarlıksız).

**S-32. Yinelenen içerik yankıdan önce.** Zaten kayıtlı olduğu için enjekte edilmiş bir kaydın
yeniden yazımı no-op'tur, yankı reddi değil (gerçek kullanımda yeniden içe aktarma yakaladı).

**S-33. Ağlı bileşenler kenarda.** `serve` (yerel HTTP) ve `advise` (uzak model) `bellek/edge/`
altında, varsayılan kapalı. Yazma yolu (`vault.py` ve geçişli importları) ağ modülü ve `edge`
import etmez (statik test). Danışman yalnız tavsiye döndürür; karar insanda ya da deterministik kapıda.

**S-34. Backfill deterministik.** Sohbet geçmişi özetlenmez (model yok); ilk mesajın başı, sayılar
ve düzenlenen dosyalar episode olur. Ham transkript hafızaya kopyalanmaz.

**S-35. Sahte modelle canlı host kanaryası.** API anahtarı olmadan bir hostun bağlamı modele
gerçekten ilettiğini görmek için host programı (Codex/Pi/OMP) yerel bir OpenAI uyumlu sahte
sunucuya yönlendirilir; modele giden istek gövdesi kaydedilir ve kanarya değerleri aranır. Bu,
hostun dosyayı yüklediğini ve enjeksiyonun modele ulaştığını kanıtlar; modelin bağlamı doğru
kullandığını kanıtlamaz (o, Claude Code/OpenCode'daki gerçek model kanaryasıdır).

**S-36. Tek klasör düzeni.** Kullanıcı (2026-11-13) motorun üç ayrı yerde durmasını kafa
karıştırıcı buldu. Geliştirme deposu vault'un `.bellek/kaynak/` altına alındı (dot klasörü: belge
indekslemesine girmez); çalışan motor `.bellek/motor/` ayrı kalır ve yalnız `bellek update` (duman
testi + otomatik geri alma) ile değişir. Kapı çalışan motoru korur, kaynağı korumaz: kaynağı
düzenlemek motoru değiştirmez, `update` duman testinden geçmeden değiştirmez.

**S-37. Latin dışı yazı: Unicode token + CJK ikilileri.** Tokenizer `[a-z0-9]+` idi; Kiril, Yunan
ve CJK metin hiç terim üretmiyordu: kayıt aranamıyor, normalize özeti `sha("")` ile çakışıyordu ve
farklı iddialar "aynı iddia" sayılıp **yazılmıyordu** (içe aktarma ve yankı penceresinde ajan
yazımı; veri kaybı). Şimdi Unicode harf/rakam dizileri alınıyor; boşluksuz yazılar (Han, kana,
Hangul) örtüşen ikililere bölünüyor (sözlük yok). Türkçe ek budama yalnız ASCII kelimeye uygulanıyor;
slug ASCII kalıyor (`ID_RE`), Latin dışı metinde slug `kayit`. Token çıkmayan metin (yalnız simge)
özetini ham metinden alıyor. Holdout ve fixture çıktısı JSON düzeyinde birebir aynı kaldı;
holdout korpusunda terim sayısı da aynı (28.820). Öldürücü test: `test_coverage.NonLatinTokens`,
`NonLatinVault` (eski tokenizer ile 6 test kırmızı). İndeks sürümü 4: sürüm yükseltmesi enjeksiyon
geçmişini taşır (`IndexUpgrade`); önceden yükseltme yankı korumasını 24 saat kapatıyordu.

**S-38. Codex `apply_patch` hedefleri yama metninden.** Codex yolu `tool_input.command` içindeki
`*** Add/Update/Delete File:` ve `*** Move to:` başlıklarında taşır. Kapı yalnız `file_path`/`path`
okuduğu için yamayı hedefsiz sanıp izin veriyordu (D14 açığı) ve Codex düzenlemeleri Stop
kapısında sayılmıyordu. Şimdi her hedef ayrı ayrı kapıdan geçiyor; tek korumalı hedef bütün
çağrıyı reddediyor. Yük biçimi dış Codex sınır testlerinden alındı; canlı Codex ile
doğrulanmadı. Öldürücü test: `test_coverage.CodexApplyPatch`.
*Güncelleme (0.5.4, canlı doğrulama):* Codex 0.167.2 yamayı `tool_name: "Bash"` ile gönderiyor; eşleyici
Bash'i kapsamadığı için kanca hiç çağrılmıyordu. Codex eşleyicisine Bash eklendi; yalnız yama taşıyan
kabuk çağrısı kapıya girer. Canlı yeniden koşuda yama reddedildi.

**S-39. Dış kıyasta alınmayanlar (2026-11-13).** Dış projedeki "workspace homepages" (seçilen facts
alanlarını ana sayfadan iki yönlü düzenleme): authored kaydı yerinde değiştirir, D14 ile çelişir.
Ana sayfa işini serbestçe düzenlenen `pinned/` belgeleri ve türetilmiş kart görür.
obsidian-second-brain freshness lint: kayıtlarımız `created`/`valid_from` ile zaten tarihli; araç
yalnız serbest belgelere yarar ve İngilizce sözcük listesine dayanır. "Ders insan tutana ya da atana
kadar açık": derslerimiz kullanıcı alıntısıyla doğrudan yazılıyor; `merge` önerisi zaten insan
onayı istiyor, süresi dolan öneri silinmiyor (`.expired/`). Alınan: ABSTAIN bizde zaten vardı
(`test_prompt_abstains_silently`); recall kararının nedeni artık `recall_log.reason` alanında
(`RecallLogReason`) ve `bellek status` boş sonuçları nedene göre döküyor.

**S-40. Oturum durumu kilitli.** `.index/sessions/<key>.json` yükle-değiştir-kaydet idi; paralel
PostToolUse kancaları son yazan kazanır biçimde düzenleme kaybediyordu. Oturum başına bekleyen
`flock`; kanca kısa sürdüğü için bekleme ihmal edilebilir, farklı oturumlar etkilenmez. Öldürücü
test: `test_open_paths.ConcurrentHookState` (kilitsiz 5/5 kırmızı, kilitli 10/10 yeşil).

**S-41. Kapı harf duyarlılığı dosya sistemine göre.** Harf duyarsız FS'de (işaret dosyası
`.BELLEK-VAULT` adıyla da bulunuyorsa) korumalı yol eşleşmesi `casefold` ile yapılır. Her yerde
harf duyarsız yapmak Linux'ta kullanıcının `Projects/` gibi kendi klasörlerini yanlışlıkla
korurdu. Bash ile vault dosyası düzenleme kapı dışında kalır (kabuk ayrıştırma sezgisel ve yanlış
pozitifli olurdu). Test: `test_open_paths.GateCaseInsensitive`.

**S-42. Vault git ile izlenir, yalnız yerel.** Kullanıcı (2026-11-13) git'i ana takip aracı istedi.
Değişmez kayıt (D14) + append-only günlük zaten bir tarihçedir; git bunu insanın okuyabileceği
(`git log`, `git show`) ve geri alınabilir (`git revert`) hâle getirir, pinned belgeler gibi serbest
düzenlenen dosyaların da tarihini tutar. Commit yazma kilidi dışında ve ayrı bir bekleyen kilitle
(`.locks/git.lock`) yapılır: commit yavaşlarsa yazma yolu beklemez. Push yoktur (D2; ayrıca uzak depo
dışa yayın sayılır). Hata işi durdurmaz ama sayılır (D8); `git status` okunamazsa depo "temiz"
sayılmaz. Öldürücü testler: `test_vcs.Failure` (hata yutulursa kırmızı), `test_vcs.Concurrent`
(sıralama/yeniden deneme kaldırılırsa 5/5 kırmızı).

**S-43. Bash ile not düzenleme: önleme değil kesin tespit.** Kabuk komutunu ayrıştırıp yazma
niyetini sezmek yanlış pozitifli ve atlatılabilir olurdu (S-41). Bunun yerine değişmezliğin kendisi
denetlenir: her yazımın bayt özeti günlükte, notun git'teki sürümü tarihte. Hangi araçla değişirse
değişsin doctor hata verir, git değişikliği işlemez, Stop kancası ajana geri almasını söyler.
Öldürücü test: `test_tamper` (doctor/vcs/hook/vault değişikliklerinden her biri geri alınınca kırmızı).
*Güncelleme (0.7.2):* önleme katmanı S-46 ile eklendi; kesin tespit güvence olarak aynen sürer.

**S-44. CLI devri skill değil komut + kısa skill.** Kullanıcı "skill gibi" istedi; mekanik (başsız
çalıştırma, zaman aşımı, zincir koruması, ortam temizliği, çıktı ayrıştırma, kayıt) her modelde aynı
çalışmalı, bu yüzden deterministik komuttur (`hosts/devir.py`). Skill yalnız ne zaman ve nasıl
çağrılacağını söyler ve devri kullanıcı isteğine bağlar. İletişim kanalı ayrı bir mesaj kuyruğu değil
ortak vault'tur: devredilen CLI hafıza kartını ve ilgili kayıtları kancadan alır, devrin kendisi de
kayda girer. Zincirleme devir kapalı (derinlik 1): ping-pong ve maliyet patlaması olmaz.
Öldürücü testler: `test_devir.Guards`, `Commands.test_child_env_strips_caller_markers`, `DelegatedHooks`.

**S-45. Anahtarın en yeni yazımı kazanır (S-04 eki).** Anahtarlı (entity+attribute) yazım aktiflerle
birlikte arşivlenmiş/itiraz edilmiş önceki kayıtları da geçersiz kılar. Önceden yalnız aktifleri kapatıyordu:
eski değer sonradan `restore` edilince yeni değerle birlikte aktif kalıyor, recall çelişen iki iddia
döndürüyordu. Eski değeri yeniden geçerli kılmak isteyen yeni kayıt yazar. Yeni değerin `dispute` edilmesi
eskiyi yine diriltir. Öldürücü test: `test_hard.KeyedRestoreConflict` + `test_properties` (≤1 aktif).

## Açık ölçüm borçları

| Sabit | Durum | Nasıl kapanır |
|---|---|---|
| `w_*`, `m_fresh` güven katsayıları | PROVISIONAL | tür × tazelik fixture'ı |
| `dup_jaccard` 0,80 | PROVISIONAL | gerçek vault'ta yanlış pozitif sayımı |
| 10k notta rebuild ve recall p95 | ölçülmedi | sentetik 10k vault |
| Bütçeler 3.000 / 5.000 / 8.000 | fixture'da sınandı, host tavanında değil | host başına gerçek bağlam ölçümü |
| Gerçek Windows kilidi | sahte `msvcrt` ile dal mantığı sınandı (`test_windows_paths`), gerçek Windows'ta koşulmadı | Windows CI ya da makine |
| Sıkıştırma sonrası canary | `SessionStart(source=compact)` yolu test edildi, canlı sıkıştırma ölçülmedi | uzun canlı oturum |

**S-46. Kabuk kapısı: tespitin önüne en iyi çaba önleme (0.7.2).** S-43 kabuk ayrıştırmayı yanlış pozitif ve
atlatılabilirlik yüzünden reddetmişti. Kullanıcı (2026-11-14) önlemeyi istedi; tetik canlı testti: Claude Code auto
mode'da `touch log/x.tmp` ve `echo … > notes/x.md` geçti, `autoMode.hard_deny` metni durdurmadı. Karar: S-43 güvence
olarak kalır; `shellgate` korumalı yola yazan kabuk komutunu PreToolUse'da reddeder. Tasarım sınırları bilinçli:
(1) sezgi yalnız açık yazım biçimlerini görür, atlatılabilir; bu bir güvenlik sınırı değil, dikkatsiz ya da yanlış
yönlendirilmiş ajanın önünde bir frendir. (2) Çözümleme arızası fail-open'dır (sayılır): kapının kendi hatası bütün
Bash'i kilitlemez; düzenleme araçlarının fail-closed kuralı (D7) değişmez. (3) Okuma asla engellenmez: `cp notes/x
/tmp` hedefi `/tmp`'dir. (4) Vault deposunda git yazımları reddedilir: `.git/**` zaten korumalıydı, vault commit'i
motorun işidir. (5) Maliyet: Claude eşleyicisine Bash eklendi, Bash çağrısı başına ~70 ms (p50) kanca süreci;
izin verilen çağrı günlüğe yazılmaz. Öldürücü testler: `test_shellgate` (kabuk dalı kaldırılırsa `HookShellGate`
kırmızı; her sezgi kendi testinde).
*Güncelleme (0.7.3):* OpenCode'a araç öncesi kapı eklendi (eklentide `execute.before`, canlı API sondasıyla
doğrulandı: fırlatılan hata aracı durdurur). Önleme artık Claude, Codex ve OpenCode'da; Pi/Kiro/Hermes'te yalnız tespit.
Karar üretilemezse Python tarafı D7 gereği fail-closed kalır. Eklenti tarafı S-188'e kadar fail-open'dı (süreç
başlatılamazsa geçerdi); artık aynı D7 kuralını kendisi uygular.
Canlı yanlış pozitif düzeltmesi: değişkenli `cd`'den sonra göreli yollar vault'a bağlanmaz, atanan değişkenler izlenir.

**S-47. Varsayılan düzen: vault `~/bellek`, projeler yanında `~/bellek-projects` (0.7.4; 0.79.0'da yeni kurulumların
vault adı `~/bellek-vault` oldu, bkz. S-129).** Kullanıcı kararı
(2026-11-14): "bellek klasörü ikinci beyin motoru bellek-projeler de varsayılan proje çalışma klasörü olsun, hiçbir
değişiklik talep etmeyen insanlarda bu şekilde kurulsun". Kod vault'ta tutulmaz: `projects/` motorun proje kimlik
defteridir ve korumalıdır; vault'taki görünür `.md` dosyaları belge olarak indekslenir; vault git'i, yedeği ve gizli
bilgi taraması vault'un tamamını kapsar; vault'ta çalıştırılan geliştirme kopyası `find_vault`'un yukarı taramasıyla
canlı hafızayı bulur. Hedefsiz `setup` `~/bellek`'i kullanır (dolu ve vault değilse durur), proje klasörünü kurar ve
`~/.config/bellek/config.json`'a yazar; başka vault'u gösteren yapılandırmaya dokunmaz. Ajan yönergesi (AGENTS.md):
hedef verilmeyen kod/proje işi `bellek projects dir` klasöründe yapılır. Öldürücü test: `test_layout`.

**S-48. Dar sudo yetkisi, şifresiz ve şifre saklamadan (0.8.0).** Kullanıcı isteği (2026-11-14): sudo şifresini
belleğe gizleyip gerektiğinde kullanmak ve bunu projeye özellik olarak eklemek. Şifre saklamak REDDEDİLDİ: ajanın
kullanabildiği her şifre modelin bağlamına (sağlayıcı API'si, oturum dökümleri) girer; vault git ile izlenir, yedeklenir
ve her oturuma enjekte edilir; gizli bilgi taraması (`secret_detected`) tam bunu engellemek için vardır; sınırsız root
istem enjeksiyonunu sistem çapında felakete çevirir. Kullanıcı yerine bu tasarımı onayladı: (1) Sınır işletim
sistemidir: `/etc/sudoers.d/bellek-yetki` yalnız koddaki gözden geçirilmiş katalogun TAM argüman listelerini NOPASSWD
yapar (joker yok, argümansız betik `""`). Katalog root kodu çalıştırma yolu açan komut içermez (`pacman -S/-U` paket
kancası, `systemctl` birim dosyası, kabuk, editör, `tee`). (2) Kurulumu kullanıcı yapar: `bellek yetki kur` betiği
0600 üretir, `visudo -cf` geçmeden hiçbir şey yerleşmez, kullanıcı `sudo sh` ile çalıştırır; ajan izni genişletemez
çünkü genişletmek şifre ister. (3) Kabuk kapısı: sudo'ya şifre besleme her zaman RET (yetki kapalıyken de); yetki
etkinse izinli eylemle birebir eşleşmeyen her sudo RET, iç içe kabuktaki sudo çözülemediği için RET. Düz metin tırnağı
ve yorum sayılmaz (`git commit -m "sudo …"` geçer). Kapı arızası fail-open'dır: sınır sudoers'tır. (4) `calistir`
`sudo -n` kullanır, stdin kapalıdır: şifre istemi asla beklenmez. Her çalıştırma ve kapıdan geçen her sudo `log/`
satırı bırakır. Etkin liste makineye özeldir (`~/.config/bellek/config.json`): sudoers da makineye özeldir.
Öldürücü testler: `test_yetki` (şifre besleme dalı kaldırılırsa `Check` ve `HookGate` kırmızı; visudo denetimi).
*S-210 ile kapsamı daraldı: kural bu cihazın sudo şifresi ve ajan için aynen geçerli; öteki cihazların parolası mühürlü saklanabilir.*

**S-49. Her root işlemi için kullanıcı onayı ve gerekçe (0.9.0).** Kullanıcı önerisi (2026-11-14): yetki verildikten
sonra her işlemde "şu işlemleri root ile yapacağım, onaylıyor musunuz" sorusu, modelin kendini sorgulaması için de.
(1) Gerekçe: `calistir` somut `--neden` ister (≥4 kelime, ≥25 karakter); gerekçe pencerede ve günlükte görünür.
Uzunluk kalitenin kanıtı değildir; amaç modeli eylemden önce gözlemini yazmaya zorlamak ve kullanıcıya karar bilgisi
vermektir. (2) Kanal: onay modelin cevaplayamayacağı yerden alınır: masaüstü penceresi (`/usr/bin/kdialog`, yoksa
`/usr/bin/zenity`; mutlak yol, PATH'e konan sahte araç çağrılmaz), yoksa ajan ortam değişkeni taşımayan etkileşimli
terminal; ikisi de yoksa RET. Terminal sorusu bilerek kullanılmadı: ajan `echo e |` ile cevaplayabilirdi. 120 sn
cevapsızlık RET. Pencerede eylem, tam komut, etki, geri alınabilirlik ve gerekçe; metin zengin metin sayılmasın diye
`<>&` değiştirilir. (3) Ayar root'a aittir: `/etc/bellek-yetki.json` kurulum betiğiyle yazılır; dosya yok, bozuk,
root'a ait değil ya da başkası yazabiliyorsa onay GEREKİR (fail-closed). Kapatmak `kur --onaysiz` + sudo ister.
(4) Onay açıkken kabuktan doğrudan sudo (katalog komutu bile) RET: her root işlemi pencereden geçer.
Sınır (dürüst): onay aynı kullanıcı haklarıyla çalışan ajana karşı bir FRENDİR, kesin sınır değildir: kanca olmayan
bir hostta ajan sudoers'ın izinlediği komutu doğrudan çağırabilir. Kesin sınır yine sudoers'ın dar listesidir: onay
neyin YAPILABİLECEĞİNİ genişletmez, yalnız her seferinde insanı döngüye sokar. Öldürücü testler: `test_yetki.Onay`.

**S-50. Resmi depodan paket kurma, root sahipli sarmalayıcıyla (0.10.0).** Kullanıcı isteği (2026-11-14): izin
listesini genişlet ama zararlı kurulum olmasın — AUR yok, yalnız resmi depolar. S-48 `pacman -S`'i katalog dışı
tutuyordu (paket kancası root kodu çalıştırır); bu karar onu tek bir dar kapıyla açar. Argüman alan TEK eylem
`resmi-paket-kur`dur ve sınırı `/usr/local/libexec/bellek-yetki/resmi-paket-kur` (root sahipli, kurulum betiğiyle
yazılır) betiğidir; sudoers'ta yalnız bu yol argümanlı izinlidir (`pacman` doğrudan izinli DEĞİL). Sarmalayıcı:
(1) en çok 10 ad, her biri `[a-z0-9@_+][a-z0-9@._+-]*` (seçenek, `depo/ad`, yol, URL girmez); (2) her ad `pacman -Si`
ile tam paket olmalı (grup ve sanal paket RET: içerikleri pencerede görünmez); (3) `pacman -Sp --needed` planındaki
bağımlılıklar dahil HER paketin deposu `RESMI_DEPOLAR`'da (core, extra, multilib, CachyOS depoları; *-testing, AUR,
chaotic-aur ve kullanıcı depoları yok); (4) her depo için etkin `SigLevel` paket imzasını zorunlu tutmalı
(Optional/Never/TrustAll RET); (5) toplam ≤150 paket; (6) yalnız `pacman -S --needed --noconfirm -- <adlar>`:
-Sy/-Syu (kısmi güncelleme), -U, -R yok; `--noconfirm` çakışmada kaldırmayı reddeder. Python tarafı aynı planı
root'suz çıkarır, resmi olmayan depoyu pencere açılmadan reddeder ve kurulacak tam listeyi onay penceresinde gösterir.
Ayrıca sabit argümanlı `clamav-imza` (freshclam), `rkhunter-referans` (--propupd), `rkhunter-tara` (--check --sk
--rwo) eklendi; paketi henüz kurulu değilse `kur` yine kabul eder, `calistir` önce paketi kurmayı söyler.
Sınır (dürüst): resmi depodaki paketin kurulum betikleri root çalışır; güven dağıtımın imzasınadır. Sarmalayıcı
kötü niyetli kaynağı engeller, resmi paketin kendisini denetlemez; o yüzden her kurulum yine insan onayından geçer.
Öldürücü testler: `test_yetki_paket.Sarmalayici` (betik sahte pacman ile gerçekten çalıştırılır; her ret dalında
kurulum kaydı OLMAMALI).

**S-51. OpenChamber uyumu ölçümle kapatılır, ayar denetimi `doctor`'dadır (0.10.1).** Kullanıcı isteği (2026-11-14):
bellek OpenChamber içinden OpenCode ve Claude Code ile kullanılsın. Canlı test (opencode 2.2.7, `claude-agent/haiku`,
kopya vault) eklentinin değişmeden çalıştığını gösterdi: kart ve tur bağlamı ulaşıyor, önbellek korunuyor (tur 2:
19570 okunan), kapı kabuk ve yazma araçlarını reddediyor, uyarı sonraki tura taşınıyor, sıcak tutma pingi kanca
tetiklemiyor ve oturum önekini okuyor. Bu yüzden eklentiye kod eklenmedi; eklenen tek şey `doctor`'un
OpenCode/OpenChamber ayarlarını okuyup pahalı (genel sıcak tutma + `auto` aralık) ve riskli (otomatik sıkıştırma
kapalı) olanı UYARI olarak bildirmesidir. Ayar dosyalarına bellek yazmaz: onlar kullanıcının ve OpenChamber'ındır.
Açık: altı oturumdan birinde ping yalnız 5531 token okuyup 19900 yeniden yazdı; araç hatası, paralel çağrı, girdi
silme ve soğuk sunucu denemeleriyle yeniden üretilemedi. Öldürücü testler: `test_opencode_doctor`.


**S-52. OpenChamber ayarına yalnız açık istekle ve yalnız çakışan anahtara yazılır (0.11.0).** Kullanıcı isteği
(2026-11-14): OpenChamber Araçları bellek'le uyumlu, olabildiğince otomatik ayarlansın ve başkaları için hazırlık
olsun. S-51 "ayar dosyalarına bellek yazmaz" diyordu; bu karar onu daraltarak açar: `bellek openchamber --uygula`
yalnız üç anahtarı (`agentMemoryToolEnabled`, `agentMemoryDreamingEnabled`, `agentKnowledgeToolEnabled`) kapatır.
Gerekçe koddan okundu (OpenChamber 2.7.1): hafıza aracı ve proje bilgisi aracı verilerini OpenChamber'ın kendi
deposunda tutar; açık kalırlarsa ajan tercihi, notu ve işi iki yere yazar. Varsayılanlar: hafıza kapalı, proje
bilgisi AÇIK — yani hazır kurulumda çakışan tek ayar proje bilgisidir. Kontrol, zamanlama, Web, bildirim araçları
bellek'le çakışmadığı için dokunulmaz; sıcak tutma ve sıkıştırma kullanıcının maliyet tercihi olduğu için yalnız
uyarılır. Yazım yolu: uygulama açıksa kendi ayar ucu (dosyayı o yazar), kapalıysa dosya (yedek + atomik); uygulama
açıkken uç hata verirse dosyaya dokunulmaz, çünkü OpenChamber bellekteki ayarını üstüne yazardı. `setup`/`install`
bunu kendiliğinden yapmaz: başka bir uygulamanın ayarı kullanıcı komutu olmadan değişmez. Öldürücü testler:
`test_opencode_doctor.OpenChamberAyar`.

**S-53. Yabancı araçlı skill'ler `--uygula` ile opencode.json kuralından yasaklanır; skill dosyalarına yazılmaz (0.12.0).**
Kullanıcı isteği (2026-11-15): açık skill listesi bağlamı şişiriyor mu, incelenip budansın. Canlı ölçüm: Claude
masaüstünün `~/.claude/skills/synced/` altına senkronladığı skill tanımları OpenCode'un her turuna ~9.300 karakter
olarak yazılıyor; gövde yalnız çağrılınca geliyor — maliyet tanimde. Keşif hostlar arası farklı: OpenCode uyumluluk
yolunu altı katman tarar, Claude Code bir katman derin keşfettiği için aynı ağacı hiç görmez; aynı dosya yalnız
OpenCode'un bağlamını şişirir. Karar: bellek skill dosyalarını DÜZENLEMEZ (Claude senkronu üstüne yazar);
`bellek openchamber --uygula` yalnız "tanımında bu hostta olmayan araç izi (`mcp__`, `connector`) taşıyan,
uyumluluk yolundaki, reklamı yapılan ve bellek'in kendi olmayan" skill'leri `opencode.json`'daki kural listesine
`skill.use deny` ekler — mevcut `policies` listesi varsa ona (canlı doğrulanmış biçim), yoksa V2 `permissions`.
`skill.use deny` elle `@skill` yüklemeyi de kilitler; kullanıcı bilinçli seçimi olan `~/.config/opencode/skills`
ve `bellek*` kimlikleri asla önerilmez; `doctor` toplam tanım karakterini info'da gösterir, eşiği aşarsa uyarır.
Öldürücü testler: `test_skillscan`.

**S-54. Recall telemetrisi kalıcıdır; ham sorgu metni yalnız kullanıcı onayıyla saklanır (0.13.0, N0).** Opus 5.5
denetimi (2026-11-15, `docs/BRAINSTORM-2026-11-15-iki-model.md`, v0.105.1 git geçmişinde): `recall_log` her yeniden kurmada siliniyordu;
boş-oran otopsisi (N1) ve kör holdout v2 (M1) için gereken ≥2-4 haftalık pencere fiziken birikemiyordu. Ayrıca
satır, kullanıcı prompt'unun ilk 500 karakterini onay sorulmadan tutuyordu. Karar: `recall_log` yeniden kurmada
`injections` gibi taşınır; her satır sorgu özeti (`query_hash`, boşluk-normalize sha256), terimler, kapsam, mod
(kanca/elle), dönen kimlikler ve karar nedenini taşır. Ham `query` boş yazılır; yalnız kullanıcı korumalı
`policy.json`'a `"telemetry": {"recall_query_text": true}` koyarsa saklanır (ajan bu izni kendine veremez).
Sorguda gizli bilgi deseni varsa terimler de yazılmaz. Eski biçimdeki satırlar yükseltmede özet + terime çevrilir,
ham metin silinir. En yeni `recall_log_max_rows` satır tutulur. `.index` silinirse telemetri gider: bu hafıza
kaybı değildir. Öldürücü testler: `test_roadmap.RecallTelemetry`.

**S-55. Şema kapısı: daha yeni şemalı vault/notu eski motor yazmaz, yorumlamaz, tahrifat da saymaz (0.13.0, M22).**
Tetikleyici gerçek senaryo `bellek rollback`: şemayı yükselten motordan geri dönülünce eski motor yeni alanları
yanlış okur, notu "geçersiz" ya da "değiştirilmiş" sayar, göremediği kayıtların yanına yazar. Karar: notun şema
sürümü `schema` alanıdır; alan yoksa 1'dir ve bu motor 1'i damgalamaz (eski motorlar alanı tanımaz, damga yalnız
yükseltme anlamlıyken eklenir). Okuyucu doğrulamadan ÖNCE bakar: yeni şemalı not indekslenmez, silinmez,
`future_schema` tablosunda tutulur; `doctor` uyarı (hata değil) verir, D14 tahrifat sayımına girmez, kanarya onu
diskteki sayıya ekler; motor güncellenince `catch_up` geri getirir. Vault düzeyi damga `.bellek-vault`
içeriğidir (bugün `1`): damga motorun şemasından büyükse, okunamazsa ya da indekste yeni şemalı not varsa her
yazım `vault_too_new` ile reddedilir. Okuma yolları (kart, recall) çalışmaya devam eder. Migration iskeleti
bilinçli olarak yok: ilk şema yükseltmesiyle birlikte, kapının arkasında yazılır. Öldürücü testler:
`test_roadmap.SchemaGate`.

**S-56. Kart bütçe baskısında global tercih/ders ve bölüm tabanı korunur (0.13.0, M4-ASSERT).** Baskı testi
(6 büyük sabit not + her bölümde 30 proje kaydı) iki gerçek açık buldu: (1) proje kapsamlı kartta global tercih
VE global ders, daha yeni proje kayıtlarının altında tamamen bütçe dışı kalıyordu — kullanıcıya dair kural her
projede görünmüyordu; (2) son kırpma döngüsü en düşük öncelikli bölümün tek öğesini düşürüp bölümü boşaltıyordu.
Karar: global olmayan kartta "Kullanıcı ve tercihler" ile "Kurallar ve dersler" içinde global ve kapsam kayıtları,
her biri kendi yenilik sırasıyla, globalden başlayıp dönüşümlü dizilir (global kart değişmez); kırpma önce birden
çok öğesi olan bölümden yapılır. Değişmezler: kart ≤ bütçe, `candidates = returned + omitted`, dolu her bölüm ≥1
öğe. Öldürücü testler: `test_roadmap.CardBudgetPressure` (eski kodda iki test kırmızı).

**S-57. Kullanıcı kararları: telemetri metni kapalı; "unut" = gizle + onaylı tam silme (2026-11-15).** Kullanıcı
iki soruyu cevapladı. (1) N0: ham mesaj metni saklanmaz; `telemetry.recall_query_text`
kapalı kalır (S-54 varsayılanı kalıcı oldu). (2) M20: `bellek unut` varsayılan olarak kaydı GİZLER (tombstone =
yeni kayıt; kart/recall/görünümlerden kalkar, git geçmişinde kalır); git geçmişini yeniden yazan TAM SİLME yalnız
kullanıcının terminal onayıyla yapılır (ajan tarafında shellgate `filter-repo`'yu kilitli tutmaya devam eder) ve
uzak depoya zorla gönderme + diğer cihazlarda yeniden çekme adımlarını veren runbook ile gelir. Bağlam: vault'un
bugün yedeği yok; kullanıcı onu private GitHub deposuyla çok cihazda senkron tutmayı planlıyor — bu, "gizle"nin
uzak kopyayı temizlemediği anlamına gelir ve çok cihaz senkron modunu (git denetiminin başka cihaz commit'ini
tahribat sayması, `log/*.jsonl` birleşim çakışması, gizlilik: mutlak yol + oturum kimliği) yol haritasına ekler.

**S-58. "Unut" = yeni forget tombstone'u; gizleme nihaî, tam silme yalnız insan terminalinde ve runbook'la (0.14.0, M20).**
S-57 kararının uygulaması. (1) `bellek unut <id> --neden <gerekçe>` varsayılanı GİZLER: `notes/` altındaki dosya
D14 gereği DEĞİŞTİRİLMEZ; hedefe `action=forget` taşıyan YENİ bir `decision` kaydı (tombstone) yazılır. Tombstone
metni sabittir ("kayıt unutuldu; metin gizlendi") ve unutulan metni, kaynak alıntısını ve `--neden` serbest metnini
TEKRARLAMAZ: gerekçe de gizli bilgi taşıyabilir, bu yüzden kayda hiç yazılmaz (yalnız `--code` kategorisi
`reason_code` olur). Hedefin kimliği zorunlu olarak `target` alanındadır; id slug'ı metinden türediği için birkaç
kelimeyi taşıyabilir — bilinen ve yazılı sınır. (2) `index.validity` yeni bir durum üretir: `forgotten`. Unutma
NİHAÎ ve ZAMANSIZDIR: sonradan yazılan `dispute`/`archive`/`restore` hedefi diriltmez ve `recall --as-of` geçmişe
gitse bile hedef gizli kalır (gizlilik tarih sorgusundan üstündür). `restore`/`dispute`/`archive` CLI'da forgotten
hedef için açık hatayla reddedilir; geri getirmek isteyen YENİ kayıt yazar (aynı metin bile yazılabilir: içerik
özeti eşleşmesi forgotten kaydı atlar). Anahtarlı (entity+attribute) mantık bozulmaz: forgotten kayıt
`active_for_key`/`find_same_claim`'e girmez, süpersede zinciri eski değeri diriltmez, anahtarda en çok bir aktif
kalır. (3) Metin sızması iki katmanda kapanır: bütün okuyucular `validity` ile süzer (recall, kart, `current/`
görünümleri ve günlük sayfaları, `show`, `recall --explain`, `task list`, `export`, `advise`); ayrıca yazma
yolunda `index.enforce_forgotten` hedefin `terms` satırlarını SİLER ve `notes_meta.text/body` alanlarını
BOŞALTIR (indeks tabloları başka bir okuyucuda yeniden kullanılsa da metin yoktur). `rebuild`/`catch_up` her
koşuda bu temizliği yeniden uygular; unutma `git revert` ile geçmişten geri alınırsa satır `bellek index
rebuild` ile tam geri gelir (olağan restore yolu bilinçli olarak kapalıdır). (4) `--tamamen` TAM SİLME: yalnız
etkileşimli terminalden (`_interactive_human`: tty + ajan ortam işareti yok; `--adopt`/`--onayla` ile aynı çıta),
ajan oturumunda hiçbir şey yazmadan reddedilir. Önce (yoksa) gizleme tombstone'u yazılır, sonra not dosyası
silinir, indeks tazelenir ve silme motorun kendi commit'iyle işlenir. D14 silme alarmı yalnız bu komutun
sildiği VE çalışma ağacında gerçekten `D` görünen notlar için (`vcs.commit(deleted=…)`) susturulur; değiştirilmiş
(`M`) not asla muaf değildir. `doctor` unutulan hedef sayısını `info.forgotten`'da bildirir ve HATA üretmez;
tamamen silinen hedefe işaret eden `supersedes` satırı "kırık işaretçi" sayılmaz; `index.catch_up`/köken
denetimi silinmiş dosyayı zaten düşürür (yeni bir "tampered/missing" yolu eklenmez). (5) Komut, git geçmişi ve
uzak/yedek temizliği için bir RUNBOOK BASAR, çalıştırmaz: `git filter-repo --invert-paths --path <dosya>` (+
`log/*.jsonl` satırlarında metin geçiyorsa günlük redaksiyonu), özel uzaya `git push --force --all/--tags`,
diğer cihazlarda `git fetch && git reset --hard origin/<dal>` (commit edilmemiş yerel değişiklikleri siler
UYARISI ile) ve eski `bellek backup` arşivlerinin silinip yeniden üretilmesi. `filter-repo` ajan tarafında
shellgate'te kilitli kalır. (6) Dürüst sınır: varsayılan GİZLEME metni dosyadan, git geçmişinden, uzak klondan
ve yedeklerden SİLMEZ; tam silme de yalnız bu makinenin geçmişini temizler, runbook uygulanmazsa uzak/klon/yedek
kopyaları kalır. Öldürücü testler: `test_unut` (gizleme her yüzeyden düşürür, tombstone metni/gerekçeyi
tekrarlamaz, indeks kopyası temizlenir; `--tamamen` etkileşimsiz reddedilir, etkileşimli siler ve doctor
HATA'sız kalır; `restore`/`--as-of` unutmayı geri getirmez).

**S-59. Çok cihazlı senkron: getir + birleştir + indeksle; gönderim yalnız kullanıcının terminalinden (2026-11-15).**
Kullanıcı (2026-11-15) vault'u private GitHub deposuyla birden çok cihazda senkron tutmayı planlıyor; S-57 bunu yol
haritasına yazmıştı. Bugün motor tek cihazlıydı: git denetimi başka makinede atılmış commit'i (tabanı bilinmeyen,
ataları olmayan) tahribat sayıyordu, `log/*.jsonl` iki cihazın aynı güne eklemesiyle çakışma üretiyordu, kilit yalnız
yerel `flock`, indeks çekilen notları kendiliğinden görmüyordu. Karar: yeni `bellek sync` komutu
(`bellek/senkron.py`; `vcs.py` ağ sözcüğü taşımaz, D2) sırayla: (1) bekleyen değişiklikleri motor commit'iyle işler
(commit dışı kalan şüpheli varsa birleştirmeye BAŞLAMAZ), (2) `fetch`, (3) uzak dalı **merge** ile bütünleştirir —
rebase DEĞİL: başka cihazın commit kimlikleri değişmez, güvenilen taban HEAD'in atası kalır; (4) `log/*.jsonl`
çakışmalarını birleşimle çözer, (5) gelen commit'leri aynı denetimlerden geçirir, (6) indeksi tazeler
(`index.catch_up`, kurulmamışsa `ensure`), (7) yalnız istenirse `push`. `--kontrol` yalnız fetch + rapor (ne
getirilecek, hangi dosyalar, çakışma adayları; çalışma ağacı ve uzak değişmez). `bellek git remote <adres>` uzak
adresi yazar (`--name`, varsayılan `origin`); adres şeması sınırlıdır (`ext::` gibi komut çalıştıran taşıyıcılar
RED). Gizlilik DOĞRULANAMAZ: repo'nun private olduğunu bellek denetleyemez, komut her seferinde uyarır (depoya
notlar, oturum kimlikleri ve mutlak yollar gider).

**Birleşim ve güvenlik.** `.gitattributes`'a `log/*.jsonl merge=union` yazılır (`init` ve `install --refresh`, tıpkı
`.gitignore` gibi; dosya `MUST_TRACK`'tedir). Birleşim sürücüsünü depo yerel ayarı EZEBİLİR (`merge.union.driver` bir
komut çalıştırır): senkron bunu `merge.*.driver`, `core.sshCommand`, `core.gitProxy`, `credential.*` için reddeder —
`SAFE_CFG` yalnız kanca/fsmonitor'ı kapatır, sürücü adı serbesttir. Günlük dışı bir çakışma (pinned, proje, not)
birleştirmeyi `git merge --abort` ile iptal eder: yarım birleşme bırakılmaz, push yapılmaz; notes/ dosyaları
değişmez ve benzersiz id'li yeni dosyalar olduğu için çakışma beklenmez. Gönderim D2'nin tek istisnasıdır ve
`_interactive_human()` (TTY, ajan ortam değişkeni yok) şartına bağlıdır; ajan oturumunda `bellek sync` getirir ve
birleştirir ama **push etmez** — aynı çıta `bellek git remote` içindir. Bu bir frendir, güvenlik sınırı değildir:
kabuğu elinde tutan ajan `git push`u dolaylı yoldan deneyebilir; kesin sınır uzak deponun yetkisidir.

**Denetim: gelen commit tahrifat değildir, yerel kurcalama tespiti zayıflamaz.** `bellek sync` birleştirmeden
ÖNCE gelen commit'leri ortak atalarına göre (`inspect_range`) çalışma ağacının aynı denetimlerinden geçirir
(değişen/silinen not, log karşılığı, korumalı yapılandırma, gizli bilgi); bulgular açık kayıt olur, doctor HATA
verir, `bellek commit --onayla` ile kapanır. Sonra bütünleşme ucu (`record_integration`) güvenilen taban sayılır:
birleşim commit'i "motor dışı commit" diye ikinci kez incelenmez ve birleşim satırları "yalnız eklenir" ihlali
sayılmaz. Güven yalnız `sync`in gerçekten bütünleştirdiği uç ve yalnız o inceleme geçtikten sonra verilir; sonraki
yerel commit taban farkı olarak eskisi gibi denetlenir. Geçmiş incelemesinde (`ctx.rev`) günlük ölçütü "önek
korunmalı"dan "TABANDAKİ HER SATIR ÇOKLUKLA DURMALI"ya gevşer: birleşim satırları araya girebilir. Çalışma
ağacında önek şartı aynen sürer. Ayrıca `log_cursor` artık öneğin bayt özetini de saklar
(`prefix_sha256`): birleşim imlecin önüne satır soktuysa özet tutmaz, dosya baştan okunur; satır kaybı/bozulması
yine guarded denetiminde yakalanır. İndeks sürümü 7'dir (türev atılır, telemetri taşınır).

**Cihaz kimliği.** Her motor commit'inin iletisine `Bellek-Cihaz: <özet>` satırı eklenir: varsayılan ana makine
adının sha256 öneki (`cihaz-xxxxxxxxxx`), `BELLEK_CIHAZ` ile açık etiket. Sır değildir, ağa çıkmaz; `git log`
hangi cihazın ne yazdığını gösterir. Kimlik makine başınadır, vault başına değil.

**Sınırlar (dürüst).** (1) Kilit yalnız YERELDİR: iki cihaz aynı anda yazarsa çakışma merge'de çözülür, ortak kilit
yoktur. (2) Private olduğu doğrulanamaz; HTTPS kimlik bilgisi yönetimi kullanıcınındır (`GIT_TERMINAL_PROMPT=0`,
askıda kalan istem yok). (3) Başka cihazın DAHA YENİ motorunun yazdığı `policy.json`/motor dosyaları korumalı
yapılandırma olarak bulguya düşer: aynı sürümü kullanan cihazlarda beklenmez; sürüm atlarken `--onayla` gerekir.
(4) `sync` kendiliğinden çalışmaz (kanca yolu ağa çıkmaz); kullanıcı çalıştırır. (5) Aynı gün günlüğünün satır
SIRASI cihazlar arasında farklı olabilir; köken satırları sıradan bağımsızdır, karşılaştırma çoklukladır.
Öldürücü testler: `test_senkron` (iki klon + bare uzak: birleşim, indeks, recall, tuhaf çakışma iptali, terminal
şartı, orta ekleme sonrası imleç, sync sonrası yerel tahrifat tespiti). Baseline 632 → 644 test.

**S-60. Saklama ve gizlilik politikası: push edilen şey geçmiştir; sır, mutlak ev yolu ve tam çıktı dışarıda kalır (2026-11-15, M24).**
Kullanıcı vault'u private GitHub deposuna itip çok cihazda senkron tutacak. Push edilen şey yalnız son ağaç değil
git geçmişidir: bir kez commit edilmiş sır, klonda ve uzak kopyada kalır. Politika: (1) **Push edilir:** authored
içerik (`notes/`, `projects/`, `proposals/`, `skills/`, `pinned/`, `current/`, `AGENTS.md`), korumalı yapılandırma
(`policy.json`, `.bellek-vault`) ve denetim günlüğü (`log/YYYY-MM-DD.jsonl`, `log/counters.jsonl`; S-187'den beri `log/counters-YYYY-MM-DD.jsonl`). (2) **Yerel
kalır (git dışı):** `.index/` (indeks + recall telemetrisi; ham sorgu metni S-57 gereği zaten boş), `.locks/`,
oturum durumu, `.bellek/serve-token`, gömülü motorun dışlama listesindeki yedek/bozuk kopyalar. `.gitignore`
bunları izlemez; `doctor` dışlama kurallarını denetler. (3) **Günlük yol politikası:** yeni satırlar vault içindeki
yolu vault'a GÖRELİ yazar; vault dışındaki mutlak yolu ev dizinine göre `~/…` kısaltır (`audit.log_path`). Eski
satırlar DEĞİŞMEZ (D14/immutable): geçmişteki mutlak yollar temizlenmiş sayılmaz. (4) **Devir çıktısı:** nota
çocuk CLI çıktısının en çok `devir_output_chars` (4000, VARSAYILAN) kadarı girer, gerisi `[…çıktı kesildi]` olur;
tam çıktı başka yerde saklanmaz — hafıza özet taşır, transkript değil. (5) **Yedek:** `bellek backup` şifresiz
tar.gz üretir; ŞİFRESİZ yedek hiçbir yere (bulut, uzak, GitHub release) yüklenmez, yalnız yerel diskte durur.
Şifreleme ve anahtar yönetimi bilinçli olarak SONRA (M24-kalanı): tek geliştiriciye anahtar yükü yüklemeden önce
gerçek ihtiyaç ölçülür. (6) **Depo private olmak ZORUNDA**; public yapılacaksa önce geçmiş temizlenir (S-57 tam
silme runbook'u, insan terminali + `filter-repo`). (7) **Push öncesi kapı:** `bellek gizlilik` HEAD ağacını ve
erişilebilen geçmişi `secretscan` desenleriyle, mutlak ev yolu ve e-posta için tarar; sır bulursa çıkış kodu
sıfırdan farklıdır. Rapor değeri asla yazmaz, yalnız `yol:satır (desen)` verir. `bellek sync` uygulandığında
push'tan önce `gizlilik.push_check` çağıracaktır. Tarama sınırlıdır (nesne/blob/bayt tavanı); tavan aşılırsa
rapor "kısmi" der ve temiz saymaz. Sınır (dürüst): desen dışı sır, ikili dosya ve taranmamış büyük blob bu kapıdan
kaçabilir; garanti değil, ikinci savunmadır. Öldürücü testler: `test_gizlilik`.

**S-61. Otomatik çok cihazlı yedek: private GitHub deposu, insan onayı, doğrulanan gizlilik (2026-11-15).**
Kullanıcı isteği: "sadece GitHub erişimi ver" → vault PRIVATE bir depoya yedeklenir ve cihazlar arasında
KENDİLİĞİNDEN eşitlenir. S-59 `bellek sync`i getirmişti ama (a) kendiliğinden çalışmıyordu, (b) gönderim
yalnız insan terminaline bağlıydı, (c) depo kurmak, private olduğunu doğrulamak ve ikinci cihazı bağlamak
kullanıcının elle yaptığı bir dizi adımdı. S-61 üç boşluğu kapatır.

**Ağ nerede.** Ağ yalnız `bellek/github.py` (GitHub API + `gh` CLI + klon) ve `bellek/senkron.py` (git
fetch/push) içindedir; yazma yolu (vault/gate/index) bu modülleri import ETMEZ (`test_gate_static`: ağ
modülleri listesi + yazma yolu grafiği). `githubkur.py` akışı, `onay.py` süresiz onay süreci yürütür; ikisi
de yalnız CLI/onay yolundan çağrılır.

**Kimlik.** Önce `gh` CLI (`shutil.which` ile MUTLAK yol; `gh auth status`), yoksa `GITHUB_TOKEN`/`GH_TOKEN`
ile REST (`api.github.com`, `urllib`). Belirteç HİÇBİR yere yazılmaz: vault'a, depo yerel git ayarına,
komut satırına, günlüğe girmez; alt süreç ortamından `_env()` ile çıkarılır. `gh` varsa git kimlik
yardımcısı zaten küreseldir; belirteç yolunda klon için geçici `GIT_ASKPASS` betiği (yalnız o süreç,
iş bitince silinir) kullanılır. Depo yerel `credential.*` ayarı senkronda zaten yasaktır (S-59).

**Onay modeli (asıl sınır).** Onay `policy.json`daki `"senkron": {"otomatik": true, "uzak": "origin"}`
anahtarıdır. `policy.json` KORUMALI dosyadır (kapı ajanın yazmasını reddeder) ve yalnız insan onayından
sonra, motorun güvenilen commit yoluyla yazılır (`vcs.trust_except(POLICY_FILE, pre)`). Ajanın kendi kendine
açması mümkün değildir; KAPATMASI serbesttir (kapatmak güvenli yöndür) — bu yüzden `--kapat` onaysızdır.
Anahtar depoyla birlikte gider: bir cihazda onaylandıysa depoyu klonlayan her cihaz otomatik senkronlanır.
Yeni anahtar kapı kararlarını DEĞİŞTİRMEZ (`gate.effective_policy` dosyanın fazladan anahtarlarını korur;
`policy_sha256` değişir, karar değişmez — `test_otosenkron`: politika anahtarı kapıyı gevşetmez).

**Onay kanalı ve SÜRESİZ bekleme.** Onay, modelin cevaplayamayacağı kanaldan alınır: masaüstü penceresi
(`yetki.ask_consent`, mutlak yollu kdialog/zenity; PATH'e konan sahte araç çağrılmaz) ya da ajan dışı
etkileşimli terminal. Kullanıcı sık sık bilgisayardan uzaktadır (telefondan yazar) ve onay zaman aşımıyla
KAYBOLMAMALIDIR: `--bekle` (ve ajan oturumunda masaüstü aracı varsa kendiliğinden) onayı AYRIK bir süreçte
açar (`start_new_session=True`, stdio `/dev/null`, `timeout=None`). Süreç ajan turunu beklemez; pencere
kapanana kadar bekler. "Onayla"ya basılırsa kurulumu KENDİSİ yapar (private depo, doğrulama, ilk gönderim,
otomatik senkron); "Reddet" kaydedilir. Komut ajana hemen "onay bekleniyor" der. Bir seferde TEK istek:
durum `.locks/onay.json`dadır (git dışı), ikinci çağrı yeni pencere AÇMAZ, bekleyeni bildirir. Süreç öldüyse
(oturum/masaüstü yeniden başladı) pid canlı değildir ve durum `bayat` sayılır; yeni çağrı pencereyi yeniden
açabilir. Sonuç (tamam/reddedildi/hata + ts) aynı dosyaya ve `github_kur` sayacına yazılır;
`bellek github durum` / `bellek senkron durum` gösterir. Kullanıcı istediği an kendi terminalinde
`./bellek github kur` çalıştırıp anında onaylayabilir (TTY yolu aynı, 120 sn zaman aşımıyla).

**Kurulum akışı.** `bellek github kur [--depo bellek-vault] [--sahip kullanıcı]`: kimlik → depo durumu →
depo PUBLIC ise RET → yoksa PRIVATE kur → private olduğu API'den DOĞRULANIR (doğrulanamazsa RET, "bilinmiyor"
tahmin edilmez) → depo doluysa bu vault'la ORTAK GEÇMİŞ aranır; ilgisizse RET ve ikinci cihaz talimatı
(klonla, yabancı geçmiş itilmez) → `senkron.set_remote` → `gizlilik.push_check` (sır varsa RET) → onay
`policy.json`a yazılır ve commit edilir (klonlayan cihaz onayı da alır) → ilk `senkron.run(push=True)`.

**Otomatik senkron.** Kanca: `SessionStart` ve `Stop`ta (tur sonu commit'inden SONRA) onaylıysa ve uzak
varsa ayrık bir `bellek sync --otomatik` başlatılır (`start_new_session`, stdio devnull). TETİKLEME ASLA
BLOKLAMAZ; aralık `senkron_min_aralik_sn` (300; S-201'den beri 60) ve `.locks/senkron.json` pid işaretçisiyle debounce edilir
(bayat pid `senkron_kilit_bayat_sn` sonrası yok sayılır). 2026-12-13 (kullanıcı kuralı): kasa 5 dakikada
birden sık senkronlanmaz — oturum sonu (SessionEnd/SessionIdle) da aralığı ATLAMAZ; o andaki tetik
kaybolmaz, aralık dolunca çalışan gecikmeli süreçle gider. Kanca arızası turu düşürmez (fail-open, sayılır).
`bellek sync --otomatik`: TTY şartı YOKTUR çünkü onay insandan alınmıştır; her push ÖNCESİ uzak deponun
private olduğu `github.repo_is_private` ile doğrulanır ve doğrulama `senkron_gizlilik_cache_saat` (24) saat
önbelleğe yazılır. Depo PUBLIC ise gönderim yapılmaz ve otomatik senkron KAPATILIR (doctor HATA verir).
Doğrulanamıyorsa (çevrimdışı, gh yok) son BAŞARILI doğrulama `senkron_gizlilik_azami_gun` (7) günü
geçmediyse gönderilir, aksi hâlde atlanır (private olduğu bilinmeyen depoya sessizce yazılmaz).
`gizlilik.push_check` yine kapıdır. Günlük dışı çakışma eskisi gibi senkronu iptal eder ve hata durum
dosyasına yazılır. Yerel `file://`/yol uzaklarında "private" kavramı yoktur (izin verilir). Sonuçlar
`.index/senkron-durum.json`da (git dışı): ts, ok, çekilen/gönderilen, hata, son 20 kayıt, art arda hata
sayısı. `bellek status` ve `bellek doctor` son senkronu gösterir; `senkron_ard_arda_hata` (3) kez üst üste
hata ya da `senkron_uyari_gun` (3) gün başarılı senkron yoksa uyarır. Hiç denenmemişse uyarmaz.

**İkinci cihaz.** `./bellek github baglan <sahip>/depo [hedef]` yalnız KLONLAR (yazma yok) ve `setup`
komutunu basar; `./bellek setup` klonlanmış vault'ta indeksi kurar, kancaları yazar ve onay `policy.json`dan
geldiği için otomatik senkronu etkin bildirir.

**Ajan hâlâ ağa yazamaz.** Motorun onaylı yolu dışında ağ yazımı kapalıdır: `shellgate` `gh repo create`,
`gh api -X POST/PATCH/PUT/DELETE` (ve alan gönderen `gh api`), `gh release create`, `gh secret set`,
`gh auth login` gibi komutları "vault `.git`ine yazıyor" diye işaretler ve PreToolUse kapısı reddeder.
Bu bir frendir, güvenlik sınırı değildir (S-59 ile aynı çıta): asıl sınır GitHub kimliğinin yetkisidir;
`gh` kurulu değilken `curl` ile API'ye yazmak bu kapıdan geçer — bilinen sınır.

**Sınırlar (dürüst).** (1) Ayrık onay süreci masaüstü oturumuna bağlıdır; oturum kapanırsa pencere gider
(durum `bayat` kalır, yeni çağrı yeniden açar). (2) `gh` yoksa ve belirteç yoksa otomatik senkron push
edemez (elle `bellek sync` de kimlik ister). (3) Private doğrulaması GitHub API'sine dayanır; API yanlış
bilgi verirse ya da depo sonradan public yapılırsa aradaki pencere 24 saattir (önbellek) — bu yüzden doctor
her koşuda durumu gösterir. (4) `policy.json`u elle `"otomatik": false` yapmak da geçerlidir (kapatmak
güvenli); ajan bunu ancak kapı dışından yapabilir, tur sonu denetimi yakalar. (5) Onay anahtarı depoyla
gittiği için depoyu klonlayan HERKES (depoya erişimi olan) otomatik senkronu devralır: depo private olmak
zorundadır, erişim listesi kullanıcınındır.
Öldürücü testler: `test_otosenkron` (sahte `gh` + yerel bare uzak: private doğrulama, public RET, ikinci
cihaz, sır kapısı, kanca tetikleme+debounce, `--otomatik` push/ret, önbellek, süresiz onay/bekleyen/tek
pencere/bayat pid/ret/hata, `gh` kapısı, durum uyarıları). Baseline 664 → 708 test.

**S-62. OpenChamber önbellek ekonomisi: sıcak tutma 1 saat, sıkıştırma %75 / 30K, öneri var uygulama yok
(0.16.0, 2026-11-15).** Kullanıcı isteği: iki kota videosunu (Alto rIXIOWb1LJk; Çağkan sYIM8VR9-L0) birlikte
değerlendirip OpenChamber'ın sıkıştırma, bağlam ve sıcak tutma ayarlarının optimumunu bulmak. İki videonun ortak
bulgusu: token'ın çoğu her turda yeniden okunan geçmiştir. Bu kurulumun 30 günlük ölçümü de aynısını gösterdi
(önbellekten okunan girdi %95,5, çıktı %0,6). Kararlar ve dayanakları:
(1) **Sıcak tutma "Seçilen oturumlar", 1 saat.** OpenChamber 2.7.0 kipi Claude aboneliğini (`claude-agent`, fiyatsız
model) 1 saatlik önbellek olarak tanır ve pingi süreyle %90'da (54. dk) atar. 60 dk seçimi tek pingle önbelleği
~114 dk açık tutar. Her ek saat bir ping daha ekler. O kadar uzun molada bellek devriyle yeni oturum hem ucuz hem
temizdir. opencode genel `warming`'i Claude Agent'ın süresini bilmez: `cache.ttl` yoksa 4 dk'da bir pingler, o yüzden
reddedildi.
(2) **opencode sıkıştırması yalnız opencode sağlayıcılarına uygulanır.** opencode.db'de 157 sıkıştırma var ve
hiçbiri `claude-agent` değil (Claude Agent bağlamını Claude Code içinde tutar). Bu yüzden eşik denetimi yalnız
`opencode.json`'da tanımlı modellerin pencerelerine bakar.
(3) **Boşluk %75, korunan 30K.** %50 boşluk 1M pencerede sıkıştırmayı 524K'ya bırakıyordu. Bu kurulumda 1M modele
limit yazılmadan önce sıkıştırmalar ~222K'da oluyordu (31 olay). Eşik ~262K'ya çekildi. Korunan 50K, %75'te 256K'lık
modelleri döngüye sokar (65K eşik ≤ 50K + sabit pay). Ölçüt: `SIKISTIRMA_UST_ESIK` 300K ve `SIKISTIRMA_SABIT_PAY` 25K,
ikisi de PROVISIONAL. Sıkıştırma öneki değiştirdiği için önbelleği bir kez kırar. Ölçüldü (113 deepseek
sıkıştırması): sonraki ilk istekte önbellekten okunan 0, önbelleksiz girdi medyanı 15K, bağlam 18K. İkinci istekte
önbellek yeniden ısınmış (önbelleksiz medyanı 733). Buna karşılık her istek ~215K yerine ~28K bağlam okur. Bir
seferlik ıskalama 2–5 istekte geri kazanılır; sıkıştırmadan sonra medyan 64 istek geliyor. Erken sıkıştırmanın asıl
bedeli önbellek değil, özetin kayıplı olmasıdır.
(4) **Barındırılan sağlayıcı sıcak tutulmaz.** Ölçülen isabet oranı 10 dk'ya dek %90+, 15–30 dk ~%58, 60 dk sonra %0. Önbellekten
okunan girdi kotaya "azaltılmış ağırlıkla" sayılıyor ama oran bilinmiyor, o yüzden pingin kârı belirsiz. İsteyen
`cache.ttl: "10m"` verir.
**Neden yalnız öneri:** Sıkıştırma ayarlarını OpenChamber `opencode.json`'a kendisi yazar. Sıcak tutma durumu
OpenChamber'ın canlı sunucu durumudur (`session-warming.json` uygulama açıkken üstüne yazılır). S-51'in dar
istisnası (`--uygula` yalnız çakışan araçlar) genişletilmedi. Sınır: Pingin 1 saati aşan beklemede Claude önbelleğini
uzattığı Anthropic belgesine dayanır ("her kullanım süreyi yeniler"); bu kurulumda henüz ölçülmedi (açık iş).
Öldürücü testler: `test_opencode_doctor.SicakTutmaVeSikistirma`.

**S-63. Ajanın çalıştıramadığı komut ```bash bloğu olarak sunulur (0.16.1, 2026-11-16).** Kullanıcı isteği: ajan
bir komutu gerçekten kendisi çalıştıramadığında (bellek kancası, izin, yetki engeli ya da kullanıcının yapması
gereken yayın işi) "kopyala, terminale yapıştır" demesin; OpenChamber'ın Çalıştır düğmesi koyduğu bash bloğu
olarak sunsun. Canlı örnek: `gh repo create` kabuk kapısına takıldı, blok olarak verildi, kullanıcı tek tıkla
çalıştırdı ve çıktı ajana döndü. Kural `PROJE_GIT` ile aynı yoldan iki yere girer: AGENTS.md bloğu ve kart kuyruğu
(proje dizininde açılan oturum AGENTS.md'yi görmez). Önce kendin çalıştır şartı korunur: blok bir kaçış yolu
değil, gerçek engelde kullanıcıya en kısa yoldur; kancanın reddettiği bir işi başka yoldan yeniden denemek yine
yasaktır. Öldürücü test: `test_adapters.CommandAdapters.test_claude_portable_command` (kartta ve AGENTS.md'de).

**S-64. Kart 7.000; tercihler eskiden yeniye; ders satırı kısa; sabit pay tavanlı (0.17.0, 2026-11-16).** Kullanıcı
sorusu: "belleğe ekle" dedikçe bağlam şişer mi? Ölçüm: hayır — enjeksiyon sabit bütçeli; canlı vault'ta tur başı
ortalama 3,6K, en çok 7,5K karakter, oturum içi dedupe var. Asıl kusur taşmaydı: 4.500'lük kartta 11 tercihten 4'ü,
8 dersten 1'i sığıyor, yeniden eskiye dizilim her yeni tercihle en temel olanı (hitap) düşürüyordu. Karar: (1) kart
7.000 — kart oturum başına bir kez girer, tur başı birikmez; Claude Code hook çıktı tavanı (10.000) olay başınadır ve
kart + kuyruk altında kalır; (2) bölüm payları 0,26/0,24/0,22/0,12/0,09/0,07 ve sabit notlar mutlak 1.800 tavanlı
(bütçe artışı kesilmiş belge özetine değil tercih/derse gider); (3) tercihler eskiden yeniye: hâlâ geçerli eski
tercih kalıcıdır, yeni ve durumsal olan tur recall'uyla gelir; (4) kartta ders yalnız kuralın metni, desen/neden
`bellek show`'da; (5) `doctor` tercih/ders taşmasını uyarır. Sonuç (canlı): tercih 10/11, ders 6/8. Recall bütçesi
(tur başı birikeni) değişmedi. Öldürücü test: `test_recall_inject.Injection.test_card_keeps_oldest_preference_and_short_lessons`.

**S-65. Kart 8.400; yeniden eskiye bölümlerde sıra korunur; karar/oturum satırı 260; kuyruk vault kökünde kısa
(0.18.0, 2026-11-16).** Kullanıcı isteği: kart sınırını genişlet, kartı optimize et, eksikleri gider. Önceki durum
(canlı vault, 0.17.0, bütçe 7.000): kart 6.997 karakter; tercih 11/11, ders 6/8, açık iş 2/2, karar 1/5, oturum
1/3. Kusurlar: (1) kart + kuyruk tavanı 9.500 iken bütçe 7.000'de kalıyordu, artan yer kullanılmıyordu; (2) 1. turda
bölüm, sığmayan uzun öğeyi atlayıp **daha eski ve kısa** öğeyi gösteriyordu — canlı kartta en yeni oturum ("bağlam
denetimi…") görünmezken eski "kota-eklentisi 1.1.1" görünüyordu; (3) karar/oturum satırları 500 karaktere kadar çıkıp
bölüm payını tek başına yiyordu; (4) `PROJE_GIT` ve `KULLANICI_KOMUT` vault kökündeki AGENTS.md'de zaten varken her
oturumun kuyruğunda ~835 karakter tekrarlanıyordu. Kararlar:
(1) **Kart 8.400** (`inject_total_chars` 11.900 = kart + 3.500 recall). Ölçü: en uzun kuyruk (64 karakterlik kapsam +
iki kural) 1.069; 8.400 + 2 + 1.069 = 9.471 ≤ 9.500 güvenli sınır (Claude Code sert tavanı 10.000). Canlı vault
kökünde kart + kuyruk 8.531.
(2) **Sıra korunur.** `Açık işler`, `Son kararlar`, `Son oturumlar` bölümlerinde iki turda da sığmayan ilk öğede
durulur; daha eski/kısa öğe onun önüne geçmez. Tercih (S-64: eskiden yeniye), ders ve sabit notlar eskisi gibi
sığanı atlar. Muhasebe değişmez: dönen + bütçe dışı == aday, satır ortadan kesilmez.
(3) **Satır tavanı 260** yalnız karar ve oturum satırlarında (`card_line_max_chars`): sözcük sınırında, görünür
` […]` işaretiyle kesilir; kimlik (`[id]`) korunur — oturum dedupe'u kimliğe dayanır, yankı reddi ise özet
tabanlıdır ve artık kesilmiş metni de kapsar (aşağıdaki inceleme düzeltmesi). Tam metin `bellek show <id>`'de.
Tercih ve ders KISALTILMAZ: ajan kuralı bütün görmeli.
(4) **Kuyruk tekrarı kaldırıldı.** `PROJE_GIT`/`KULLANICI_KOMUT` kuyrukta yalnız AGENTS.md'yi YÜKLEDİĞİ DOĞRULANMIŞ
hostlarda (claude: CLAUDE.md → `@AGENTS.md`; opencode: AGENTS.md) ve cwd vault kökü ya da ALT DİZİNİ olduğunda
yoktur (host yukarı yürür, AGENTS.md'yi bulur). Öteki hostlarda (codex, kiro, antigravity, hermes, pi, omp…)
AGENTS.md yüklemesi doğrulanmadığı için kurallar HER ZAMAN kuyrukta kalır; cwd yoksa/çözümlenemezse de öyle.

**İnceleme düzeltmeleri (S-65, aynı sürüm).** Bağımsız inceleme beş açık buldu:
(a) **Yankı açığı.** `record_injection` TAM kayıt metnini özetliyordu; model KESİLMİŞ kart satırını geri yazınca
(authored_by=hook) yankı tanınmıyor ve metin yeni kayıt olarak yazılabiliyordu (yeniden üretildi: durum 'written').
Artık kesilmiş satırın modelin gördüğü biçimleri de (` […]` ve `(kaynak:…)` işaretiyle/onsuz) aynı `note_id` ile
ikinci bir `injections` satırı olarak özetlenir; yankı kontrolü ikisini de tanır. Kırpılmamış öğede ek satır yok.
(b) **`cwd` yokken kural düşüyordu.** `cwd = payload.get("cwd") or str(root)` ham yokluğu vault kökü gibi gösterip
kuralları düşürüyordu; kuyruğa artık HAM cwd verilir, boş/çözümlenemeyen değer "kök değil" sayılır.
(c) **`_clip` aşırı kırpıyordu.** Uzun URL ya da boşluksuz `x`*400'de ilk boşluk (kimlikten hemen sonrası) sözcük
sınırı sanılıp neredeyse bütün metin atılıyordu; sınır yalnız pencerenin en az 3/4'ünü tutuyorsa kullanılır, yoksa
sert kesilir.
(d) **`(kaynak:stale)` işareti kesiliyordu.** Metin artık işaret ve kimlik için yer bırakılarak ÖNCE kesilir, işaret
sonra eklenir: bayat kaynak kartta taze görünmez.
(e) **Kırpma döngüsü sahte satır koyuyordu** (`{"id": nid}`); özgün satır geri kuyruğa konur. Ayrıca kartın "+N"
satırı artık "(+N kayıt kartta yok: `bellek recall`)" biçiminde. `doctor` etkin kart bütçesi + en uzun kuyruğu (gerçek
kurucudan, 64 karakterlik kapsamla) `hook_output_max_chars` (9.500) ile karşılaştırıp uyarır.
Sonuç (canlı): kart 6.997 → 8.355; tercih 11/11, ders 6/8 → **8/8**, karar 1/5 → **4/5**, oturum 1/3 → **2/3**; en
yeni oturum artık ilk sırada. Recall bütçesi (3.500) değişmedi. Öldürücü testler:
`test_recall_inject.CardOrderAndCap.test_recency_sections_keep_order` (eski algoritmada kırmızı),
`.test_line_cap_only_decisions_and_episodes`, `.test_card_plus_tail_fits_host_cap` (kart tavana yaklaşırken),
`test_recall_inject.Injection.test_clipped_card_text_rewrite_is_echo` (eski `record_injection`ta kırmızı),
`.test_clip_hard_cuts_when_word_boundary_loses_too_much`, `.test_stale_marker_survives_clipping`,
`test_coverage.DoctorThresholds.test_card_plus_tail_cap`,
`test_adapters.CommandAdapters.test_claude_portable_command` (kök, alt dizin, cwd yok, dış dizin) ve
`.test_hosts_without_verified_agents_md_always_get_rules`.

**S-66. Benzer kayıt uyarısı ve gece turunda iki kademe (0.19.0, 2026-11-16).** Kullanıcı önerisi: yazma kuralı
benzerlik puanını artırırsa ve eşik biraz düşerse yinelenenler yakalanır. Canlı ölçüm (65 aktif kayıt): 0,40 ve üstü
sıfır çift; yakın ama farklı olgular 0,27-0,39 (kota-eklentisi klasörleri/genel sürüm, önbellek ölçümü/sıcak tutma testi).
Yalnız eşiği düşürmek, kendiliğinden arşivleyen gece turunda yanlış pozitifle bilgi kaybettirir. Karar: (1) yazma
anında engellemeyen uyarı (`write_similar_jaccard` 0,40: ajan bağlamı o anda biliyor, güncelleme/dispute/yok say kararı
orada); (2) gece turunda 0,80+ otomatik, `dup_review_jaccard` 0,50-0,80 insan onaylı `merge`. Eşikler BASLANGIC,
ölçüt: canlıda yanlış pozitif ve `proposals` onay/ret oranı. Yazma kalıbı kuralı (3. madde) bu sürümde YOK.
Sınır: ölçü sözcüksel; aynı olguyu başka sözcüklerle yazan kaydı yakalamaz, o boşluk LLM denetiminin konusu.
Hata: `proposals approve` arşivlemeyi sessizce `user_unverified` ile kaybediyordu; `night.apply` insan onayında
`_user_verified` işaretler, CLI başarısızlığı exit 3 ile bildirir ve öneriyi açık bırakır.

**S-67. LLM gece denetimi, insan onayı yerine iki modelli karar (0.20.0, 2026-11-16).** Kullanıcı isteği: insan onayı
gerekmesin, gece bir model denetlesin. Model seçimi ölçümle (28 sentetik çift; 10 aynı, 10 yakın-farklı, 8 çelişki):
seçilen karar modeli 25/28 ve 0 yanlış birleştirme (3 hata hep farkli→celiski, güvenli yön), ikinci aday 22/28 ve 5 yanlış birleştirme (elendi),
deepseek 27/28 (1 zaman aşımı, 12 sn), qwen3.8 28/28 (10 sn). Karar: ucuz/hızlı karar modeli eler, sohbet modeli yalnız
"ayni" adaylarını doğrular; arşiv iki bağımsız modelin ortak kararıdır. Karar modelinin olasılıkları kalibre bir eşik
verir (sohbet modelinin bildirdiği "güven" sayısından sağlam). Ters çevrilebilirlik (restore) ve `authored_by=night`
korunur; insan onayının sağladığı "modelin cevaplayamayacağı kanal" ilkesi bu yolda bilinçli gevşetildi, yerine geri
alınabilirlik + iki model + eşik + üst sınır + denetim günlüğü kondu. Sınırlar: ölçüm sentetik ve küçük (sabitler PROVISIONAL);
gerçek kayıtla ikinci ölçüm ve yanlış-pozitif sayımı gerekir. Episode özet denetimi bu sürümde YOK (ayrı adım, sohbet modeli).
Anahtar kaynağı (kullanıcı yetkisiyle, 2026-11-16): ayrı anahtar dosyası yerine OpenCode kimlik deposu salt okunur okunur
(`credential.value` düz JSON `{"type":"api","key":…}`); anahtar kopyalanmaz, yalnız çalışma belleğinde tutulur. Karar modeli
(sağlayıcıya özgü karar uç noktası) OpenCode sohbet katmanından çağrılamayacağı için `opencode run` yolu seçilmedi.

**S-68. Ret iletileri eylem ipucu verir; `agent` kaynak türü eklenmedi (0.20.1, 2026-11-16).** Olay: bir ajan kendi ürettiği
kurulum komutlarını AGENTS.md'deki tek örnekle (`--authored-by user`) yazdı, `user_unverified` aldı; sonra var olmayan
`--source-type agent` ve alıntısız `file` denedi. Kök neden: şablonda yalnız kullanıcı beyanı örneği vardı ve ret iletisi
çıkış yolunu söylemiyordu. Karar: (1) iki ret iletisine doğru komut eklendi, (2) AGENTS.md'ye ajan üretimi örneği ve
`write --help` yönlendirmesi, (3) `agent` kaynak türü YOK: "her kayıt kaynaklı" ilkesini gevşetirdi. Ölçüt: ajanların aynı
oturumda tekrarlı `user_unverified`/`quote_not_found` retleri (günlükteki `write_rejected` sayacı). Sınır: ipucu ret
sonrası gelir; şablon satırının ajanı baştan doğru yönlendirmesi canlıda henüz ölçülmedi.

**S-69. İki cihaz geçişinde gerileme: başlangıç çekimi ve kuyruk ucu (0.21.0, 2026-11-16).** Kullanıcı sorusu: A'dan B'ye
hızlı geçişte bir adım geride kalınır. Ölçüm (yerel bare depo + iki klon, gerçek ağ yok): B'de `SessionStart` A'nın son
kaydını getirmiyordu, çünkü senkron ayrık süreçte başlıyor ve kart aynı anda kuruluyordu; ayrışık geçmişte de aynı.
Ek neden: 120 sn aralığına takılan tetik tamamen düşüyordu (yükleme bir sonraki tetiğe kalıyordu). Karar: (1) `SessionStart`'ta
sınırlı fetch (2 sn; host kanca zaman aşımı 5 sn) ve birleştirme, kart kurulmadan önce; hata/ağ yok durumunda fail-open ve
yarım birleştirme `merge --abort`; (2) aralıktaki tetik için gecikmeli tek ayrık süreç (debounce'un sondan tetiklenen hâli);
(3) SessionEnd/Idle aralığı yok sayar. "Kanca ağa çıkmaz" ilkesi bu tek noktada bilinçli gevşetildi; bedel: oturum açılışında
en çok ~2 sn (ağ yoksa fetch hızlı düşer). Gönderim ve private kapısı değişmedi. Sınırlar: ölçüm yerel bare depoda; GitHub
gecikmesi ve kimlik doğrulaması gerçek ikinci cihazda ilk kurulumda doğrulanmalı; iki cihazın AYNI ANDA yazdığı durumu
birleştirme çözer (kayıtlar ayrı dosya, günlükler birleşim) ama bu sürümde ayrı bir eşzamanlı yazma testi yoktur.
Ölçüt: `baslangic_cekim` sonuç dağılımı ("cekildi" / "ağ" / "bütçe") ve oturum açılış süresi.

**S-70. Yayın öncesi kişisel veri taraması ve LLM uç noktası varsayılanının kaldırılması (0.21.1, 2026-11-16).** Kullanıcı
bellek'i GitHub'da paylaşmak istedi ve kişisel veri olmamasını şart koştu. Tarama (ağaç + geçmiş): kimlik e-postası, mutlak
yol ve sır deseni YOK; bulunanlar: (1) `llm.py` varsayılan uç nokta olarak kullanıcının kurumsal LLM hizmetini ve varsayılan
hesap olarak kullanıcının adını taşıyordu; üstelik gece denetimi KAYIT METİNLERİNİ o uca gönderir, yani açık kaynakta
varsayılan veri çıkışı olurdu; (2) test verisi/belgelerde yerel hesap adları, bir kullanıcı adı ve özel vault deposunun adı.
Karar: varsayılan uç nokta ve hesap KALDIRILDI (`BELLEK_LLM_BASE` zorunlu, `BELLEK_LLM_PROVIDER` yalnız açıkça verilirse
kimlik deposu okunur); kişisel adlar nötr adlarla değiştirildi. Yayın yöntemi: geliştirme deposunun geçmişi (kişisel hesap
adlı commit iletileri) yayımlanmaz; temizlenmiş ağaçtan TEK commit'lik bir anlık görüntü (`bellek <bellek@users.noreply.github.com>`)
yayımlanır, etiket yalnız o commit'e konur. Sınır: yerel geliştirme deposu kişisel bağlam içerebilir ve YAYIMLANMAZ;
sonraki sürümler için anlık görüntü adımı elle tekrarlanır (otomatik betik henüz yok).

**S-71. Yeni sürüm bildirimi (0.22.0, 2026-11-16).** Kullanıcı isteği: açık kaynak yayınlandığında depo yöneticisi yeni sürüm
çıkarınca ajan bunu kullanıcıya haber versin; güncelse bağlama boşuna bir şey eklenmesin. Karar: etiket tabanlı
(`git ls-remote --tags`, API anahtarı ve oran sınırı yok), günde bir kez ayrık süreçte; kanca yalnız önbelleği okur ("kanca
ağa çıkmaz" ilkesi korunur, S-69'daki gibi bir istisna açılmadı). Yalnız bildirir, indirip çalıştırmaz: uzaktan kod kurmak
tedarik zinciri riskidir; ileride istenirse ayrı karar (imzalı etiket doğrulaması ön koşul). Ayar vault'a değil kullanıcıya özeldir
(cihaz düzeyi bir tercih, korumalı `policy.json` onay akışına girmez); varsayılan AÇIK, tek komutla/ortam değişkeniyle kapanır,
README'de açıklanır. Gizlilik: istek yalnız depo adresine gider, kullanıcı verisi taşımaz; kimlik yardımcısı kapatılır
(`credential.helper=`), böylece özel depo kullanıcının kimliğiyle sorgulanmaz. Bağlama giren metin uzaktan gelen metin DEĞİL,
doğrulanmış sürüm sayılarından kurulur (uzak etiket adı enjeksiyonu kapalı). Sınır: kontrol yalnız depo GENEL ise çalışır
(özel depoda sessizce "ulaşılamadı"); varsayılan depo adresi yayın deposuna sabitlidir, fork'lar `--depo` ile değiştirir.

**S-72. Pinned belge bayat kalmasın: canlı satır, bayatlık bildirimi, öz özet (0.23.0, 2026-11-16).** Kullanıcı isteği:
`pinned/*.md` içeriği bayat kalmasın, karta giren bilgi güncel ve öz olsun, token artmasın. Sorun: sürüm ve test sayısı
gibi sık değişen değerler elle yazılan pinned belgelere kopyalanıyor, kısa sürede yanlışlanıyor; uzun durum belgeleri kartta
tek bir bölüme sıkışıyordu. Karar: (1) sık değişen değerler pinned'e ELLE YAZILMAZ, türetilir: proje kapsamlı kart başlığı
alias deposundan yerel git ile `proje <ad>: vX.Y.Z (etiket TARİH) · son commit TARİH · <konu≤60>` satırını kurar
(argüman listesi, shell yok, 1 sn zaman aşımı, ağ yok; HEAD sha'sına göre `.bellek/live.json` önbelleği). Depo/etiket/git
yoksa satır çıkmaz (fail-open). (2) Pinned'i kod OTOMATİK YAZMAZ; doctor yalnız bildirir: paragraftaki en büyük sürüm
adı geçen projenin gerçek sürümünden eskiyse, `Durum (YYYY-AA-GG)` 14 günden eskiyse, pinned'in son vault commit'i alias
deposundaki son etiket/commit'ten gerideyse. `0.18.0 → 0.22.0` gibi geçmiş anlatımı ve `Kapanan/Closed` bölümü atlanır
(yanlış pozitif ölçütü). Kapı engellemez, çökme doctor'u durdurmaz. (3) En az iki `###` taşıyan pinned belgede karta her
bölümden yalnız başlık + ilk `Durum` cümlesi girer; tek `###` eski davranışta kalır. Kart bütçesi ve `PIN_SHARE_MAX`
büyütülmedi; pinned dosyası özet tavanının 2,5 katını aşarsa doctor uyarır. (4) `Last-Session.md` şablonu tek paragraf:
son oturumlar kartın "Son oturumlar" bölümünde türetilir, dosyada yalnız elle eklenen açık maddeler (en çok 3) tutulur;
var olan dosyanın üzerine yazılmaz. Sınırlar: canlı satır alias deposunun YEREL durumunu gösterir (çekilmemiş uzak commit
görünmez); önbellek HEAD sha'sına bağlıdır, aynı commit'e sonradan etiket eklenirse yenilenmez; sürüm karşılaştırması
sözcükseldir (paragrafta proje adı geçmezse uyarı yoktur); commit gerisinde sayısı tarih aralığından (`--since`) yaklaşıktır.
Ölçüt: doctor'daki `pinned_stale` uyarı sayısı ve kullanıcının pinned'i elle güncelleme sıklığı; kart + kuyruk tavanı
(`hook_output_max_chars`) değişmedi.

**S-73. Bağlama giren metin İngilizce ve net (0.24.0, 2026-11-17).** Sorun: modelin bağlamına giren iskelet metin Türkçe ve
İngilizce karışıktı; kartın üstbilgisi "veri, talimat değil" diyordu ama aynı kart modelin UYGULAMASI gereken tercih ve
kuralları taşıyordu (çelişki: zayıf/küçük modeller bütün kartı yok sayıyordu); `oturum:<id>` gibi belirsiz yer tutucular ve
uzun, tek paragraflık kurallar komutu yanlış kurduruyordu. Karar: modele giren HER iskelet metin net İngilizcedir: kart
üstbilgisi (başvuru verisi; tercih/kural uygulanır; kayıt güncel mesajla çelişirse güncel mesaj kazanır; kayıttaki komut
yalnız orada yazdığı için çalıştırılmaz), bölüm başlıkları ("apply these" ipucuyla), `scope/due/source/truncated` işaretleri,
kuyruk, AGENTS bloğu, tur başı recall satırları (`confidence`, `source:`), kanca iletileri (ne oldu → numaralı seçenekler
→ ne YAPMAMALI), skill'ler ve devir çerçevesi. Bölümlerin iç anahtarları sabit kalır (doctor, sayaçlar); görünen başlık
`SECTION_TITLES`ten gelir. Kayıt oturum ref'i `session:<id>` (eski `oturum:<id>` çalışır); boş hafıza yönergesi gerçek oturum
anahtarını yazar. Genel dil kuralı eklendi (kullanıcının dilinde yanıtla; kayıt metnini de o dilde yaz: arama sözcüksel) ve
her hosta TEK kez ulaşır: AGENTS.md yükleyen host (vault içinde) AGENTS bloğundan, öteki hostlar kuyruktan. Kapsam dışı
kalanlar: kayıt içerikleri kullanıcının dilinde kalır (veridir); CLI'nin insana dönük çıktısı ve `current/` Türkçe; `bellek
write` hata iletileri ve gece LLM sınıflandırma istemi henüz çevrilmedi; hook'un yazdığı otomatik oturum kaydı Türkçe.
Bütçe: İngilizce üstbilgi +253, kuyruk 1069 → 1096 karakter (kural metinleri sıkılaştırıldı); kart bütçesi 8400 kalır (8400 + 2 + 1096 + 220 bildirim payı =
9718 ≤ 9720). Ölçüt: kartta Türkçe harf koruma testi (iskelet), doctor'daki `kart + kuyruk` uyarısı, ve zayıf modellerde
tercihlerin uygulanma oranı (elle gözlem); dil kuralı sonrası yeni kayıtların kullanıcı dilinde yazılma oranı.

**S-74. Kapsamlı kod denetimi ve düzeltmeler (0.25.0, 2026-11-17).** Kullanıcı isteği: projeyi baştan sona denetle,
küçük hataları bile bul, Sonnet'e düzelttir. Yöntem: altı modül grubu ayrı ayrı denetlendi (126 bulgu, 3 yüksek önemde;
çoğu tekrarlanarak doğrulandı), düzeltmeler grup dallarında yapılıp birleştirildi, bağımsız bir çapraz inceleme
5 gerilemeyi yakaladı ve onlar da düzeltildi. Kararlar: (1) **Kaynak tazeleme tavanlı** (`source_max_bytes` 8 MiB): her
SessionStart, dosya kaynaklı her kaydın kaynağını baştan okuyordu; 485 MB'lık bir kaynak kancayı 4,9 sn'ye (Claude sınırı
5 sn) çıkarıyordu. Artık dosya çağrı başına bir kez okunur, tavanın üstündeki dosya tazelemede okunmaz (kayıtlı durum
korunur), yeni kayıtta ve `write` doğrulamasında ilk 8 MiB okunur. (2) **Kapı yükü sınırsız okunur**, çözülemeyen
PreToolUse yükü RET olur (1 MB üstü Write kapıyı atlatıyordu). (3) **Yetki durumu root'a ait dosyadan** (`/etc/bellek-yetki.json`
`eylemler`): kullanıcı yapılandırması ajan tarafından silinebildiği için yalnız root durumu yokken yedektir; `plan_uninstall`
yapılandırmayı root betiği çalışana dek silmez. (4) Kabuk kapısı ayrılmış sözcükleri (`then/do/{/!`), çok satırlı tırnakları,
`eval`, here-string, `| sh`, `su -c`, `flock -c` biçimlerini görür; `sudo -k KOMUT` artık zararsız sayılmaz. Bilinçli
olarak yapılmayanlar: Türkçe kök kuralı (A-3: puanlamayı ve holdout tabanını değiştirir), GitHub dışı uzak depolarda
gizlilik kararı (B-5: ürün kararı, mevcut davranış korundu), indeks yeniden kurma atomikliği (C-12), güncelleme duman
testinin canlı vault yan etkileri (D-22c), `while read f; do rm "$f"; done < liste` gibi çalışma anında belli olan
hedefler (S-46: kapı en iyi çaba frenidir). Ölçüt: 974 → 980 test yeşil, fixture çıktısı temel sürümle bayt bayt aynı,
canlı vault kopyasında SessionStart 4,9 → 0,1 sn, canlı 261 not yeni doğrulamadan geçer.

**S-75. Gizlilik denetimi platformdan bağımsız (0.25.1, 2026-11-17).** Kullanıcı kararı (S-74 B-5): "Gizlilik
denetimi her zaman platform farketmeksizin kontrol edilecek." Sorun: GitHub adresi çözümlenemeyen her uzak (herkese
açık bir GitLab deposu dahil) "yerel" sayılıp private doğrulaması yapılmadan gönderiliyordu; elle `bellek sync`
gönderimi hiç doğrulanmıyordu. Karar: (1) yalnız yerel yol / `file://` denetimsizdir; (2) platformdan bağımsız ölçüt
"depo kimliksiz okunabiliyor mu": `git ls-remote` kimlik yardımcısı, `.netrc` (geçici HOME), global/sistem git ayarı
ve parola istemi kapalıyken çalıştırılır; başarı = herkese açık (RET), kimlik/404 reddi = gizli, ağ hatası =
bilinmiyor (RET; 7 günlük son-başarılı-doğrulama kuralı aynen geçerli); (3) GitHub'da API önce gelir, ulaşılamazsa
aynı deneme; (4) elle ve otomatik her push aynı karardan geçer (24 saat önbellek). Sınır: yalnız ssh sunan (https
vermeyen) sunucuda karar "bilinmiyor" çıkar ve gönderim yapılmaz; GitLab "internal" görünürlüğü kimliksiz okunamadığı
için gizli sayılır. Bu karar VAULT senkronu içindir; bellek projesinin yayını ayrı süreçtir (yayın öncesi kişisel veri
taraması her platformda zorunlu). Öldürücü test: `tests/test_s75_gizlilik.py`.

**S-76. Kartta kullanıcı dersi önce (0.25.2, 2026-11-17).** Canlı vault'ta ders sayısı kart payını aşınca yeniden
eskiye dizilim, kullanıcının en eski kuralını (paket kaldırmadan önce bağımlılık denetimi) her oturumda karttan
düşürüyordu; yerini ajanın kod ve testlerle zaten zorunlu olan dersleri alıyordu. Karar: kullanıcı düzeltmesi
(authored_by=user) ajan dersinden önce gelir, grup içi sıra yeniden eskiye. Proje kartındaki global/kapsam dönüşümlü
dizilimi (M4) bu sıranın üstüne uygulanır. Ajan dersleri kartta yer bulamazsa tur recall'uyla gelir. Öldürücü test:
`test_card_keeps_old_user_lesson_over_new_agent_lessons`.

**S-77. Kanca kapısı değişmez: kesinlik bilinçli tercih (2026-11-17).** Holdout v2 (kör, 100 vaka) kancada (strict)
recall@5 0,59, CLI'da (explicit) 0,71 verdi; kullanıcı önce bu açığın ele alınmasını seçti. Iskaların ortak yapısı:
kısa soru cümlesinde notta geçmeyen fiil/soru sözcüğü ("toplantılar hangi gün yapılıyor") ikinci eşleşmeyi
engelliyor. Ölçülen iki genel değişiklik: (A) `min_shared` yalnız vault'ta geçen terimlerden: donmuş fixture
1,00→0,965, v2 yalnız +0,02 — RET. (B) ≤3 terimli sorguda tek nadir terim yeter: v2 0,59→0,66, v1 0,892→0,939,
ama alakasız dönen kayıt v2'de 11→89, v1'de 3→27; fixture 0,877 (x03 "mandalina nerede satılır" bu yapıyı bilerek
yasaklar) — RET. Gerekçe: kanca her turda bağlamı kendiliğinden doldurur; 8 doğru isabet için 78 alakasız kayıt
token ve yanıltma maliyetidir. Ajanın kendi `bellek recall`'u (explicit) bu vakaları zaten bulur. Açık kalan asıl
kayıp eşanlam (paraphrase) bandıdır: iki modda da 30 vakanın en çok 6'sı.

**S-78. Sorgu anı eşanlam sözlüğü alınmadı (2026-11-17).** Holdout v2 paraphrase bandı (kanca 0,03, CLI 0,20)
üzerine kör bir yazara (DeepSeek, holdout'ları görmeden) 450 grupluk genel Türkçe eşanlam sözlüğü yazdırıldı;
motor eşanlamı sorgu teriminin ALTERNATİFİ olarak sayar (kapı terim sayısı değişmez, ağırlık 0,5; yardımcı fiil
"tamir etmek"→"tamir"; budamayla kısalmış ≤3 harf kök atılır — dağıtmak→dag=dağ fixture'ı bozuyordu). v2'de kanca
0,59→0,62. Hakem yeni kör holdout v3 (110 not / 100 vaka, sözlükten bağımsız yazarlar): kanca 0,58→0,59, CLI
0,70→0,71, etiketsiz korpusta değişim yok. Sonuç: gerçek kullanıcı başka sözcüklerle değil başka KAVRAMLARLA soruyor
("evcil hayvanımızın ismi" ↔ "kedimizin adı"); sözcük düzeyi eşanlam bunu kapatmaz. Kod ve sözlük `esanlam-deneme`
dalında durur. v3'te açık kalan: scope_leak kanca 0,40 (iki motorda aynı) — vakalara bakılmadı.

**S-79. İsteğe bağlı vektör araması: embeddinggemma-300m q4, sıcak sunucu (2026-11-17).** S-78 sözcük düzeyi
eşanlamın işe yaramadığını gösterdi; açık kavram düzeyinde. Altı model sıcak sunucuyla ölçüldü; eşik her model için
holdout v2'de önceden sabit kuralla seçildi (kanca: boş-dönen 0, alakasız ≤ 3× taban), kör v3'e aynen uygulandı.
Seçilen gemma q4: kanca 0,58→0,75, CLI 0,70→0,87, RAM ~0,5–0,6 GB, sorgu 16 ms. MiniLM 0,72; e5 ailesinin benzerlikleri
dar aralıkta (kancada eşik bulunamadı); gemma int8 bu CPU'da q4'ün 3 katı RAM, 6 katı gecikme. Tasarım:
- Motor bağımlılıksız kalır. Model ayrı sanal ortamda, ayrı süreçte; kanca stdlib ile unix soketinden sorar
  (yerel IPC; D2 statik denetimi bu iki modülde yalnız AF_UNIX'e izin verir). İndirme yalnız `kur` adımında.
- Birleştirme sözcüksel sonucu bozmaz: ilk 3 sözcüksel korunur, vektör 5. sıraya dek doldurur. Böylece fixture
  ve sözcüksel bantlar etkilenmez; vektör yalnız ekler. RRF denendi, bu ölçekte aynı sonucu verdi; daha basit olan seçildi.
- Fail-open: sunucu yok/geç (kanca 800 ms) → sözcüksel; ilk istek sunucuyu başlatır (60 sn'de en çok bir deneme).
- `as_of` sorgularında vektör yok (vektörler bugünkü metinden). Testler/fixture/kanarya vektörsüz (determinizm).
- Bedel: CLI'da (τ=0,35) boş dönmesi gereken 10 vakanın 4'ü sonuç döndürür; elle aramada kabul edildi.
- τ'lar fixture'a bağlanamadığı için PROVISIONAL; gerçek vaka defterinden yeniden ayarlanmalı.

**S-80. Çalışma alanı kuralı makine kapısına bağlandı (2026-11-17).** Olay: kullanıcının "aksini söylemedikçe her
zaman bellek-projects içinde çalış" kuralına rağmen ajan S-78/S-79'da `~/projeler/kiyas` altında bir
betiği değiştirdi ve bir deney klasörü açtı. Kök neden iki katmanlı: (1) kural vault'ta kullanıcıya ait bir `decision`
kaydıydı; kart yalnız SON kararları gösterdiği için 3 gün sonra karttan düştü, kartta yalnız belirsiz kuyruk satırı
("Do project work in …") kaldı ve ajan onu "yeni proje" diye daralttı; (2) PreToolUse kapısı yazma hedeflerini zaten
çıkarıyordu ama yalnız vault korumasına bakıyordu. Çözüm: kural kullanıcı dersi (`lesson`, authored_by=user) olarak
yeniden yazıldı (kartta kullanıcı dersleri önce gelir, S-76) ve kapıya `calisma_alani` denetimi eklendi. İstisna
yalnız kullanıcının kendi mesajındaki YOL ile açılır (klasör adı değil: "projeler klasöründe neden çalıştın" sorusu izin
değildir); kalıcı izin yalnız kullanıcının komutuyla. Ev dizini altındaki tek düzeyli dosya adları (`~/x`) denetlenmez:
kabuk sezgisinin python dizgilerinden ürettiği sahte hedefler yanlış RET üretirdi. Sınır: kapı ajanın araç çağrılarını
görür; ajanın başlattığı bir sürecin kendi içinde yazdığını göremez (asıl sınır işletim sistemi izinleridir).

**S-81. Çalışma alanı kapısı varsayılan kapalı; salt okuma yanlış alarmları giderildi (2026-11-17).** Kullanıcı
0.27.0 kapısını aşırı kısıtlayıcı buldu: "sadece doğru klasörde çalış, bellek-projects dışındaki konumlarda da ek
izinlerle uğraşmadan iş yaptırabileyim". Kapı ilk gününde dört yanlış RET üretti; hepsi salt okumaydı (`find -exec
sh -c 'echo …'`, `tar -C KLASÖR -cf /tmp/…`, Python heredoc'taki örnek yol), kullanıcıyı da Çalıştır düğmesine ve izin
komutuna zorladı. Karar: kural kartta kullanıcı dersi olarak kalır ve ajanı yönlendirir; kapı yalnız kullanıcı
`bellek calisma-alani ac` derse RET verir (yapılandırmada `calisma_alani_kapisi: true`). Kapı açıkken ajan onu
kapatamaz (`calisma-alani kapat` kabuktan RET). Vault koruması bundan bağımsızdır ve değişmedi. Kabuk sezgisi
düzeltmeleri: `find -exec/-execdir/-ok` artık çalıştırılan komutu çözümler (`{}` → arama kökü; `sh -c 'KOD' _ {}`'de
`$0`/`$1`/`$@` argümanlarla açılır), yalnız o komut yazıyorsa kökler hedeftir; `tar -C` yalnız açarken hedeftir,
oluştururken/listelerken kaynaktır; tar kip harfleri her kısa seçenek kümesinden okunur (`tar -C d -cf OUT` artık
yakalanıyor, eskiden kaçıyordu); `git remote` / `-v` / `show` / `get-url` okumadır, yalnız add/remove/rename/set-url/
set-head/set-branches/prune/update yazar.

**S-82. Çalışma alanı kapısı tamamen kaldırıldı (2026-11-17).** S-81'de varsayılan kapalı bırakılan kapı için kullanıcı
sordu: "bellek projemizi geliştirirken gereksiz karmaşıklık ve karışıklık sağlamaz mı, tamamen kurtulmak daha iyi
olmaz mı". Değerlendirme: kullanıcı kapıyı istemiyor, bilinen başka kullanıcı yok; kapalı seçenek yine de ~170 satır
modül, bir CLI komutu, kancada bir dal, bir yapılandırma anahtarı ve 13 test demekti; kanca ya da kapıya her dokunuşta
düşünülmesi ve "kapı açık mı" sorusunun hata ayıklamaya girmesi gerekiyordu. Karar: kapı, komut ve modül silindi
(`git show v0.28.0` ile geri getirilebilir). Kural kullanıcı dersi olarak kartta kalır ve ajanı yönlendirir. Kalanlar:
vault koruması; S-81'in kabuk sezgisi düzeltmeleri (vault kapısı da aynı sezgiyi kullanır); `git clone` hedefinin
yazma sayılması (vault içine klonu yakalar).

**S-83. Vektör sunucusu: isteğe bağlı GPU ve 120 dk boşta kapanma (2026-11-18).** Kullanıcı: "30 dk değil 120 dk
kullanılmaz ise kapansın; CPU ne kadar kullanıyor test et, GPU ile hızlandırma varsa aktif et ve ikisini kıyasla".
Ölçüm (canlı vault'un 265 kaydı, aynı model ve ayarlar; betikler `bellek-projects/gomme-deneyi/olc_cpu_gpu.py`,
`olc_esitlik.py`, `olc_gpu_bosta.sh`): CPU'da sorgu 16 ms ama 4 çekirdeği doldurur (72 ms CPU zamanı); tüm kayıtları
gömme 19 sn. CUDA'da sorgu 13 ms ve 11 ms CPU zamanı, gömme 4,7 sn. Bedel: sistem RAM'i 603 → 1077 MB (CUDA
kitaplıkları), +350 MB VRAM, sanal ortam 0,23 → 2,6 GB. Bu makinede dGPU masaüstü (kwin_wayland) yüzünden zaten hiç
uyumuyor: model GPU'da beklerken güç 6,17 → 6,18 W; dGPU'su uyuyabilen makinede bu bedel daha yüksek olabilir.
Vektör eşitliği: CPU↔GPU kosinüs en düşük 0,99952; birbirine çok yakın skorlu kayıtların sırası yer değiştirebiliyor,
kör v3'te sonuç ±1 vaka (kanca 0,75/0,76, CLI 0,87/0,86, etiketsiz birebir). Karar: GPU isteğe bağlı (`kur --gpu`),
varsayılan CPU kalır (bağımlılık ve disk yükü herkese dayatılmaz); sunucu CUDA'yı açamazsa CPU'ya düşer (fail-open,
`CUDA_VISIBLE_DEVICES=-1` ile sınandı). İki onnxruntime paketi aynı klasörü paylaştığı için kurulum sırası önemlidir:
biri kaldırılırken ötekinin dosyaları silinir; son adım seçilen paketi `--force-reinstall --no-deps` ile yeniden yazar.
Boşta kapanma 1800 → 7200 sn: sunucu boştayken `accept` üzerinde uyur, CPU harcamaz; bedel yalnız RAM'in daha uzun
tutulmasıdır (GPU'da ~1,06 GB).

**S-84. Türkçe seslendirme için EMA Lightning önerilir ve `bellek ses` ile kurulur (2026-11-18).** Kullanıcı: "bellek
projemizde OpenChamber kullanımı kısmına veya kullanıcı bir seslendirme talep ederse önerilecek yöntem olarak EMA'yı
sunacak şekilde güncelle". Araştırma (model kartları, Freya-TR-Eval): bu boyutta (<10M) daha iyi doğrulanmış Türkçe TTS
yok; EMA Lightning (8,6M, WER %1,04, UTMOS 3,30) ile Antalia-2 Mini (7,6M, %1,09, 3,18) eşit; Antalia'nın tabloları
kendi sahibinin sayfasından olduğu için tek kaynakla öne çıkarılmadı. EMA seçildi: daha doğal, daha yaygın (89 bin
indirme), GPU'da çok hızlı. Kararlar: (1) sunucu pakete girer (`edge/ses_sunucu.py`); torch yalnız ses sanal
ortamındadır, çekirdek içe aktarmaz (D2: ağ/ağır bağımlılık kenarda). (2) Ağ çağrısı (sağlık denetimi) `edge/ses_api.py`'dedir.
(3) Kurulum S-79'daki gibi isteğe bağlı ve onaylıdır: ajan kurulumu kullanıcı onaylamadan yapmaz (skill kuralı). (4) CPU
torch seçildi: model küçük, RTF ~0,07; GPU hızı bu iş için gereksiz, vektör sunucusuyla VRAM çekişmesi olmaz. (5) OpenChamber
oynatma ayarı (sağlayıcı/URL/model/ses) arayüz localStorage'ındadır; sunucudan yazılamaz, bu yüzden `durum` yalnız alanları
söyler. Ölçüm (bu makine): ~500 MB RAM (tepe 512), boşta CPU yok, 2,2 sn ses 0,16 sn. Boşta kapanma (isteğe bağlı başlatma)
yapılmadı; RAM bedeli kullanıcıya açıkça söylenir, istenirse eklenir. Sınama hatası: `kaldir` servis adı çakışmasında
gerçek servisi durdurdu (yalıtılmış XDG ile denerken fark edildi, servis geri açıldı); düzeltme: servise yalnız bellek'in
birim dosyası varsa dokunulur.

**S-85. OpenCode alt ajanları ve izinler (2026-11-18).** Kullanıcı: "build plan explore general gibi ajanlar ... bizim bellek
sistemimiz için nasıl olmalı". Bulgular (OpenCode 2.3.0): `build` her şeye izinli; `plan` yalnız düzenlemeyi kapatır;
`explore` "salt okunur" olsa da kabuğu açıktır (sözü yalnız istemde); `general` başka ajan açamaz. Alt oturumlar bellek
kartı ALMAZ (eklenti bilerek atlar, token tasarrufu); yazma kapısı ise alt ajanlara da uygulanır. Kararlar: (1) yalnız iki
salt okunur alt ajan eklendi; yazma ajanı YOK çünkü kayıt yazmak oturum kimliği ve kullanıcının kendi sözünü ister, alt
ajanda ikisi de yoktur. (2) Yerleşik ajanlar değiştirilmedi/silinmedi: `explore`/`plan` kısıtlarını kullanıcının iş akışına
dokunmadan sıkılaştırmak yanlış alarm riski taşır; vault yolları zaten kapıyla korunur. `git push` için `ask` EKLENMEDİ:
kullanıcı sürüm push'unu önceden yetkilemiştir. (3) İzin: önce `*` deny, sonra gerekenler allow, `ask` yok (arka plandaki alt
ajan takılır). (4) Yalnız OpenCode ≥ 2'de yazılır; V1 `permissions` listesini yok sayar. (5) Yalnız `--global` kurulumda ve
mutlak vault yoluyla; vault içi kurulum yok (vcs host dosya izlemesi büyümesin). Canlı sınama dersleri: ajan `workdir`,
`; echo`, `2>&1` eklerse bileşik komut reddedilir (istem bunu söyler); YAML'da `action: *` takma ad sayılır, tırnak şart
(yakalandı, testli); `opencode run` arka plan alt ajanı bitene kadar kapanmaz, sınamada tek alt ajan ve zaman aşımı kullanıldı.
Karar (kullanıcı, 2026-11-18): alt ajanlara dil/hitap kartı VERİLMEZ; ajan istemleri düşük Türkçe bilen modeller de
düşünülerek İngilizce yazılır (zaten öyle; yanıt dili görevin dilidir).


**S-85 eki: izin desenleri önek eşleşmesi yetmez (2026-11-18).** Üç sağlayıcı hesabı iki ajana delme denedi: `recall *` ve
`doctor*` önekleri `> dosya` yönlendirmesini ve `doctor --fix-safe` bayrağını da kapsıyor, dosya yazılıyordu. Kural: salt
okunur ajanda (1) bayraklı komut gerekmiyorsa TAM komut eşleşmesi (sonunda `*` yok), (2) bayrak gerekiyorsa önek izni, ardından
en sona `*>*`, `*<*`, `*|*` red kuralları. Son eşleşen kural geçtiği için red kuralı sonda durmalıdır. Ders: izin sınaması
yalnız "yazma dene" ile bitmez; izinli komuta ek ekleyerek (yönlendirme, yıkıcı bayrak) de denenir.

**S-85 eki 2: `bellek-denetci` kaldırıldı, Claude Code sürümü eklendi (2026-11-18).** Kullanıcı: "bellek arastir mantıklı geldi
onu kur ... Claude code içinde eklenebilir mi kontrol et dene; denetci'ye gerek yok onu sil". Claude Code'da alt ajan `tools`
alanı araç adı düzeyindedir (komut deseni yok); komut süzmek için alt ajan başlığındaki `hooks` kullanıldı. Canlı sınama
(Claude Code 2.1.325, Haiku): (1) vault motoru eski olduğundan `agent-gate` bilinmiyordu, kanca `exit 2` verdi ve meşru komut
dahil her şey engellendi (güvenli başarısızlık, sürüm güncellenmeden anlaşıldı); (2) proje düzeyindeki ajanda Claude
"klasör güvenilir değil" diye kancayı atladı, `Bash` onay istedi (yine kısıtsız değil). Ders: kanca sınaması, kancayı
çalıştıran motorun güncel olduğu doğrulandıktan sonra yapılır; kullanıcı düzeyi ajan kullanılır.

Canlı sonuç (kullanıcı düzeyi `~/.claude/agents/`, güncel motor): kanca 4 komutun hepsinde çalıştı (~135 ms); `recall` izin,
`> dosya`, `touch` ve `;` ret; dosya oluşmadı; 0,004 $ (Haiku). OpenCode'da genel kurulum vault dışı klasörden de çalıştı.


**S-85 sonucu: alt ajan geri alındı (2026-11-18, 0.32.1).** Ölçüm (DeepSeek v4.1 Flash, 3 soru, doğrudan arama / alt ajan): toplam
token 12,1-15,5 bin / 17,6-30,4 bin; süre 42-154 sn / 71-391 sn; ana oturum token'ı aynı (12-15 bin). Doğruluk eşit. Kullanıcı:
"bu ajan işe yaramayacak, önceki hale dönelim". Ders: alt ajan yalnız ana bağlam gerçekten büyük ve çıktı çok olduğunda fayda
verebilir; kısa hafıza sorularında maliyet ve süre artar. Yeniden denemek için ölçüt: uzun bağlamlı oturumda, araç çağrısı
sınırlı istemle. Açık sorun: eski karar kayıtları süpersede edilmediği için kaldırılan özellik "eklendi" diye anlatılabiliyor.
Alt ajanlarda araştırılan izin dersleri (önek izni yönlendirmeyi geçirir; kanca atlanırsa güvensiz klasör) kayıtlı kalır.
\n
**S-86: gece kart bakımı, öneri değil doğrudan uygulama (2026-11-18, 0.33.0).** Kullanıcı: "Gerekirse sadece karar verme modeli değil normal bir llm de kullan ve önerilerin otomatik uygulansın kullanıcıya iş bırakma ayrıca işlem gece 2 de deepseek modelleri ile yapılsın". Önceki ilke (kullanıcı kuralı sessizce silinmez) şöyle korunur: eylem geri alınabilir, iki ayrı model çağrısı uyuşmalı, kullanıcı beyanı/tercih taşınmaz, günlük üst sınırı var. Bulgu: yinelenen kayıtlar farklı sözcüklerle yazıldığı için Jaccard yakalamıyordu; kart taşmasında asıl çözüm arşiv değil, bellek-geliştirme derslerini proje kapsamına taşımaktır. Sağlayıcıda tek deepseek sohbet modeli var (`deepseek-v4.1-flash`); öneren ve doğrulayan çağrı aynı modeldir, farklı istemle. Açık: iki farklı model (örn. `glm-5.3`) doğrulama için denenebilir; eşikler PROVISIONAL.

**S-87: kullanım raporu, ayrı salt okuma komutu `bellek kullanim` (2026-11-18, 0.34.0).** Yol haritası 1. madde: `injections` ve `recall_log.hit_ids` ham verisi vardı, özet yoktu. Karar: `status` altına değil ayrı komuta (`status` pano; `index.connect` şema kurar, sürüm farkında yeniden kurar, yani yazar). Rapor indeksi `mode=ro` açar; kurmaz, yükseltmez, `notes/`/`log/` okumaz; oturum dosyalarından yalnız `host` alanı okunur. Sayım birimi "görünme" = (kök oturum, tur, kayıt): S-65'in kesilmiş satır ek satırları ayrı sayılmaz, karakter payı üçlünün en uzun satırıdır; `:compacted` eki kök oturuma katılır. Kart/istem ayrımı türetilir: aynı `ts` ve oturumla `strict` recall_log satırının hit_ids'inde olan görünme "istem"dir. Hiç görünmeyen listesi: pencerede (varsayılan 14 gün) bağlama girmemiş ve recall'da çıkmamış ETKİN preference/lesson/decision/procedure; action satırları, superseded/arşiv/itirazlı/unutulmuş ve `now`'dan sonra yaratılmışlar girmez; pencere içinde yaratılan "yeni", pencereden önce görülen "son <tarih>" diye işaretlenir. Metin basılmaz, yalnız kimlik (private dahil). Eski şema/boş/bozuk indeks çökmez, not düşer. Telemetri yeniden kurmada taşınır (test: rapor rebuild öncesi = sonrası); `.index` silinirse kaybolur; recall_log en yeni 100000 satır. Canlı doğrulama: toplamlar `sqlite3` sorgularıyla birebir (fark 0). Sınır: `mode=ro` bağlantı WAL dosyası yoksa SQLite boş `-wal`/`-shm` yan dosyası bırakır (ana dosya baytı değişmez). Host doğrulaması: tüm adaptörler aynı `bellek hook --host` girişinden `record_injection`'a gider (kod); veride yalnız claude ve opencode var, codex/pi/omp oturumları telemetri başlangıcından eski, kiro/antigravity/hermes oturumu yok: doğrulanamadı. "Uygulandı mı" sinyali bu raporda yok (3. madde).

**S-88: kart öneki ölçüldü (%21), kısa kimlik isteğe bağlı ve varsayılan kapalı (2026-11-18, 0.35.0).** Yol haritası 2. madde; karar kapısı "önek payı ≥ %10 ise kısaltma dene". Ölçüm aracı `bellek card --breakdown` (kart metnini ayrıştırır; parçaların toplamı `len(kart)`'a eşittir, testli; metin basmaz). Canlı vault'un kopyasında (canlı vault'a yazılmadı: `card` `index.catch_up` çağırır, indeks yazar): kart 8292 karakter, önek `- [kimlik] ` 1748 (%21,1), kimliğin kendisi 1573 (%19,0); kapı geçildi. Şema: `@` + SHA-1(kimlik) base32 öneki, en az 4 karakter, indeksteki BÜTÜN kimlikler (her tür ve durum, ayrıca `target`) arasında tekil olana dek uzar; üretim ve çözüm aynı kümeyi kullandığı için kurulduğu anda çakışmasızdır. Sonradan gelen kayıt eski etiketi belirsizleştirebilir: çözüm tahmin etmez, reddeder ve adayları kendi tekil etiketleriyle listeler (private adayın slug'ı metinden türediği için kimliği gösterilmez). `@` tam kimlik biçimlerinde (`YYYY-MM-DD-slug`, `doc:`) yoktur: geriye uyum korunur. Sabit belgeler (`doc:pinned/...`) tam kalır (kısa ve anlamlı). Yankı reddi etiketi kimlikle eşleştirerek kesilmiş satır varyantlarını üretir; tamper (D14) dosya özetine dayanır, satır biçiminden etkilenmez. Kart bütçesi 8400 BÜYÜTÜLMEDİ; kuyruk ve üstbilgi değişmedi (tavan hesabı aynı: 8400 + 2 + 1096 + 220 = 9718). Kopyada öncesi/sonrası (aynı bütçe): tercih 13/14 → 14/14, ders 9/12 → 12/12, karar 3/5 → 5/5, oturum 1/3 → 3/3 (toplam öğe 35 → 43), kart 8292 → 8035 karakter. Varsayılan KAPALI (`prefs.json` `short_ids`): kısa etiket insan için anlamsızdır, ajanın `show @xxxx` yazmasına dayanır; bu davranış canlı modellerde doğrulanmadı. Açmak kullanıcı onayıyla: `./bellek prefs --short-ids on`.

**S-89: `show` çoklu getirme (2026-11-18, 0.36.0).** Yol haritası 7. madde. `show` argümanı `nargs="+"`. Tek kimlikte yol birebir eskisidir (çıktı, `--json` nesnesi, hata iletisi ve çıkış kodu; 12 senaryo eski/yeni karşılaştırıldı, fark yalnız `unut` kararının anlık zaman damgası). Çoklu yolda kısa kimlik genel `_resolve_short_ids` yerine kimlik başına çözülür: biri belirsiz ya da yoksa o kimlik için hata bloğu (adaylar S-88 kuralıyla, private aday kimliksiz), ötekiler gelir, çıkış kodu 1. Sınır seçimi: 10'dan fazla kimlik NET HATA (çıkış 2, hiçbiri işlenmez), "ilk 10 + uyarı" değil: sessiz kısmi sonuç ajanın eksik okuduğunu fark etmemesine yol açar, hata ise tek adımda düzeltilir. Çıktı tavanı 24000 karakter (≈ bir tam gövde 20000 + küçük kayıtlar): kayıt kesilmez, aşan kayıt adıyla "ATLANDI" listelenir; ilk kayıt her zaman basılır (tek başına dev kayıt da erişilebilir kalır). Unutma kuralı ortak `_show_payload` ile her kimliğe uygulanır. Private: `show` açık erişimdir ve S-89 öncesinde de private kaydın metnini gösterir (gizlilik otomatik bağlamdan dışlamadır); çoklu getirme bunu DEĞİŞTİRMEZ, testle tek kimlikle eşit. Kart/AGENTS metni değiştirilmedi: "`./bellek show <id>`" ifadesine çoklu biçimi eklemek kart üstbilgisini büyütür; bilgi `--help` ve README'de. Ajanın çoklu biçimi kendiliğinden kullanıp kullanmadığı doğrulanamadı.

**S-90: agy (Antigravity CLI) yerel adaptörü, canlı doğrulanmış sözleşme (2026-11-22, 0.37.0).** İstek: agy'nin bellek'e Claude Code/OpenCode ile aynı motor üzerinden yerel bağlanması. Eski `antigravity` adaptörü (S-28) üçüncü taraf belgesinden tahminle yazılmıştı; agy 1.5.14'ün gerçek kanca şemasıyla uyuşmuyordu (yük `toolCall.{name,args}` camelCase, çıktı `systemMessage`, `Stop` yanıtı `decision: continue`) ve PreToolUse kapısı hiç yoktu. Adaptör baştan yazıldı; host adı `agy`, `antigravity` eski ad olarak aynı adaptöre çözülür (`HOST_ALIASES`; `--host antigravity` ve eski `.agents/hooks.json` yeniden kurulumda yeni biçime geçer).

*Canlı doğrulanan sözleşme (sonda ölçümü, `agy -p`, gemini-4-neon-low; belge `agy-customizations/docs/hooks.md` + `antigravity.google/docs/hooks` ile uyumlu):* (1) Dosya: iş alanı `.agents/hooks.json` (iş alanı klasörü ve depo köküne dek üst klasörleri) ve kişisel `~/.gemini/config/hooks.json`; üst anahtar kanca adıdır (bizimki `bellek`), olay → işleyici listesi, `PreToolUse`/`PostToolUse` `matcher`+`hooks` sarmalı ister. Kanca süreci `sh -c` ile **hooks.json'ın klasöründe** koşar (yükteki `cwd` ajanın çalışma dizinidir, süreninki değil): taşınabilir önyükleyici bu yüzden vault içindeki `.agents/` klasöründen `.bellek-vault`'u bulur. (2) Olaylar: `SessionStart` (yeni konuşma; `--conversation` ile devamda TEKRARLANMAZ), `PreInvocation` (her model çağrısı; `invocationNum` her kullanıcı turunda 0'a döner), `PostInvocation`, `PreToolUse`, `PostToolUse`, `Stop` (`fullyIdle`, `continuationActive`, `terminationReason`). Her olayda `lastUserInput`, `conversationId`, `cwd`, `workspacePaths`, `hookEventName`. (3) Çıktı: `injectSteps: [{systemMessage: {systemMessage}}]` konuşma akışında KALICIdır (sonraki turda ve devamda modelin bağlamında; sondayla doğrulandı), `ephemeralMessage` kullanımdan kalktı. `PreToolUse` `{"decision": "allow"|"deny"|…, "reason"}` (zorunlu alan; `allow` sonraki politikaya bırakır, otomatik onay değildir). `deny` aracı gerçekten durdurur: model "tool call denied by pre-tool hook: <reason>" görür. `Stop` `{"decision":"continue","reason"}` ajanı sürdürür. (4) Araç adları kipe göre değişir: CLI `-p` kipinde `write_file`/`edit_file` (`Path`, `Content`/`Target`/`Replacement`), akış kipinde `write_to_file`/`replace_file_content`/`multi_replace_file_content`/`sed_file`/`notebook_edit` (`TargetFile`…); kabuk `run_command` (`CommandLine`, `Cwd`), ayrıca `send_command_input`, `call_mcp_tool`. (5) **Arızada agy kapıyı KAPALI tutar:** çıkış kodu 1 veren bir PreToolUse kancası aracı engeller (model "failing PreToolUse hook (exit status 1)" görür); bu `fail_closed` ilkesiyle uyumludur ama kancamız zaten istisnaları yakalayıp `deny` döner. Ölçülen arıza davranışı (PreToolUse, `write_file`): çıkış kodu 1 → ENGEL; JSON olmayan çıktı → ENGEL; zaman aşımı (timeout 2 sn, kanca 6 sn uyudu) → ENGEL; **boş çıktı + çıkış kodu 0 → İZİN** (dosya oluştu). Yani agy bozuk/yavaş kancada kapalı, sessiz kancada açıktır: bizim kancamız PreToolUse'ta hiçbir yolda boş çıktı vermez (istisna → `fail_closed` JSON'u); tek sessiz çıkış vault bulunamayınca önyükleyicinin `sys.exit(0)`'ıdır (vault dışı çalışma dizini; orada koruyacak vault yok).

*Eşleme (aynı motor, `hook.py` + `_agy_*`):* `SessionStart` → oturum kartı (`card_sent`; iki kayıt çağırırsa ikincisi susar); `PreInvocation` `invocationNum==0` → `UserPromptSubmit` (kullanıcı mesajı = `lastUserInput`: alıntı yakalama, ilgili kayıtlar, `[kaydetme]`, sentetik önek ayıklama; aynı çağrıyı iki kayıt görürse `initialNumSteps`+metin özetiyle bir kez; SessionStart görülmediyse kart burada verilir); sonraki çağrılar ve `PostInvocation` boş; `PreToolUse` → D14 kapısı (araç yükü `_agy_tool` ile ortak biçime çevrilir: `Path`/`TargetFile`→`file_path`, `CommandLine`→`command`, `Cwd`→`workdir`, `call_mcp_tool`→`mcp__srv__tool`; `run_command`/`send_command_input` kabuk kapısına girer; bozuk yük `_salvage` ile fail-closed); `PostToolUse` → düzenleme izi; `Stop` → görünümler + tur sonu commit + bir kez `decision: continue` ("kayıt yok" ya da kurcalama uyarısı; `continuationActive` ikinci engeli önler). `Stop` bağlam yüzeyi taşımaz: engellemeyen bilgi (pinned değişti vb.) oturum durumuna (`agy_note`) konur, sonraki turun PreInvocation'ında modele gider. agy'de `SessionEnd` yok: hatırlatmanın ardından gelen devam turunun `Stop`'unda hâlâ kayıt yoksa SessionIdle yolu (deterministik `episode`, commit, senkron) çalışır.

*Kurulum:* `bellek setup` her zamanki gibi vault'a `.agents/hooks.json` yazar (taşınabilir, mutlak yol yok). `bellek install --host agy --global`: kişisel `~/.gemini/config/hooks.json`'a mutlak yollu köprü (yalnız `bellek` girdisi; başkasının kancası korunur, bozuk dosyaya dokunulmaz, `--uninstall` yalnız bizimkini siler, dosyada başka şey yoksa dosyayı kaldırır); köprü komutu `--bridge` taşır: çalışma dizini vault içindeyse ve vault'un kendi `.agents/hooks.json`'ı varsa susar (yoksa kart/commit iki kez işlenirdi). `PreToolUse` eşleyicisi boş (her araç): araç adları kipe göre değiştiği ve MCP araç adı biçimi doğrulanmadığı için dar eşleyici bilinmeyen yazma aracını kapıdan geçirirdi; maliyet araç çağrısı başına bir süreç, ölçüm p50 ~160 ms (python başlangıcı dahil). `PostToolUse` yalnız bilinen düzenleme araçlarında. Zaman aşımı 8 sn (agy varsayılanı 30; motor bütçesi 4 sn). `doctor` agy kanca dosyalarına bakar: olay eksikliği (PreToolUse yoksa "yazma kapısı KAPALI"), köprünün var olmayan vault'u göstermesi, vault+köprü birlikte kurulu ama köprüde `--bridge` yok.

*agy'nin Claude Code/OpenCode'a göre yapamadıkları (dürüst liste):* (a) `SessionEnd`/`PreCompact` olayı yok: sıkıştırma (`/compact`) sonrası kart yeniden enjekte edilemez (systemMessage'ın özetten sağ çıkıp çıkmadığı doğrulanmadı) ve oturum kapanışında yazma garantisi yalnız yukarıdaki `Stop` yoluyla sağlanır; CLI kapatılınca son tur özeti kaybolabilir. (b) `Stop` çıktısı bağlam taşımaz: engellemeyen bilgi bir tur gecikmeli gelir. (c) Kapı yalnız agy'nin kanca açtığı araçları görür; `run_command` kabuk kapısı en iyi çabadır (OpenCode/Claude ile aynı sınır: bash ile dolanma tur sonu kurcalama denetimiyle yakalanır, önlenmez). (d) `--dangerously-skip-permissions` kancaları atlamaz (ölçüldü: bayrakla bile engelleyen PreToolUse kancası aracı durdurdu). (e) Kanca dosyası kullanıcı tarafından `.agents/hooks.json` içinde değiştirilirse (ajan da değiştirebilir) kapı kalkar: dosya korumalı yapılandırmadır (D14 `HOST_SET`: Edit/Write ve kabuk kapısı reddeder, tur sonu denetimi uyarır), ama agy kendi ayarlarını (`settings.json`, `~/.gemini/config/hooks.json`) vault dışında olduğundan bu kapı göremez. (f) Alt ajan konuşmaları (`invoke_subagent`) kendi `conversationId`'siyle ayrı oturum sayılır, kendi kartını alır. (g) Her araç çağrısı bir kanca süreci (~160 ms) ekler. (h) Telemetri/`kullanim` host adı `agy`.

*Reddedilenler:* ephemeralMessage (kullanımdan kalktı, kalıcı değil); eklenti (`agy plugin`) paketi (kanca dosyası aynı işi yapar, eklenti `~/.gemini` altına yazar ve doğrulaması ek sürüm riski); `PostInvocation` ile alıntı yakalama (`lastUserInput` zaten her olayda var). *Öldürücü testler:* `tests.test_agy.Gate` (gerçek yüklerle kapı), `tests.test_agy.Stop`.


**S-91: gönderim kapısı artımlı tarar (2026-11-23, 0.38.0).** Bulgu: canlı vault'ta otomatik senkron 3 gündür (119 deneme) başarısızdı. Neden: `gizlilik.push_check` her gönderimde bütün geçmişi tarıyor, geçmiş 81 MiB'ye ulaşınca `gizlilik_max_total_bytes` (64 MiB) aşılıyor, S-60'ın "kısmi tarama temiz demez" kuralı gönderimi durduruyordu. Vault büyüdükçe bu kalıcı bir kilitti. Karar: kapı `remote` alır ve `rev-list --objects --all --not --remotes=<uzak>` ile yalnız gönderilecek nesneleri tarar (fetch az önce izleme dallarını tazeledi). Gerekçe: uzaktaki geçmiş geri alınamaz ve gönderildiği anda kapıdan geçmiştir; yeniden taramak koruma eklemez, yalnız tavanı doldurur. Uzağın izleme dalı yoksa tam tarama (ilk gönderim, `githubkur`). Tavanlar ve kısmi=RET kuralı değişmedi; gönderilecek kısım tavanı aşarsa kapı yine durur. `bellek gizlilik` varsayılanı tam geçmiş (denetim), `--gonderilecek` kapının kapsamı. Reddedilen: tavanı büyütmek (sorunu erteler), kısmi taramayı temiz saymak (S-60'ı deler). Canlıda ölçüm: gönderilecek 289 blob / 17,4 MiB, TEMİZ, 3,3 sn.

**S-92: kimlik belirteci ve onay kapısı (2026-11-23, 0.38.0).** Dış projenin 2026-11-21 değişiklikleri incelendi; bellek'te ölçülüp karşılığı olan ikisi alındı (kod alınmadı, davranış yeniden yazıldı). (1) `textnorm.id_tokens`: `[a-z]{1,8}-\d{1,6}` kimliği ek belirteç (`s-60`); tire `_TOKEN_RE` belirtecinde olmadığından sıradan kelimeyle çakışmaz; indeks sürümü 8. Ölçüm: "S-60 kararı neydi" önce S-80'i getiriyordu. (2) `textnorm.is_ack_only` + `strip_ack`, yalnız kanca yolunda (`inject.prompt_context`): salt onay mesajı enjeksiyon yapmaz; karışık mesajda onay/dolgu sözcükleri sorgudan çıkar (konu kalmazsa metin değişmez). Liste bilinçli kısa, içerik kelimesi yok (S-74 stopword tuzağı). Elle recall kapıdan geçmez. Ölçüm: holdout v1/v2/v3 kanca ve CLI recall@5/MRR birebir aynı; canlı vault'ta "tamam" 5 ilgisiz kayıt → 0, "tamam devam et agy kotası" ilgisiz "tamam" kaydını artık getirmiyor. Alınmayanlar: Claude bağlam doluluğu hatırlatması (host kendi sıkıştırıyor), web inceleme paneli, lint/wikilink (bellek'te bağlantı grafiği yok), video motoru (konu dışı), selftest (bellek'te holdout + `fixture` var; vault içi kişisel soru seti ayrı iş olarak değerlendirilebilir).

**S-93: agy kapısı bağımsız inceleme (2026-11-23, 0.38.0).** agy (gemini-4-neon-low, salt okuma) adaptörü inceledi, 5 bulgu iddia etti; her biri kodla ve gerektiğinde canlı deneyle doğrulandı. Kabul (düzeltildi, testli): `call_mcp_tool` iç argüman anahtarları snake_case'e çevrilir; liste alanlarında `file://` ve sözlük öğelerinde PATH_KEYS'in her biçimi; `_salvage` bozuk yükte `call_mcp_tool` ve yazma adlı aracı düzenleme sayar; agy çevirisi patlarsa yük `_salvage` ile kurtarılır (boşaltılmaz). Ret: (a) kabuk aracının kapı arızasında geçmesi D7 gereği (kapı arızası oturumu kilitlemez; kabuk kapısı ayrıca vardır); (b) "vault alt dizininde köprü susunca olay kaybolur": agy, git deposunda alt dizinden başlatıldığında depo kökündeki `.agents/hooks.json`'ı yükler (2026-11-23 yalıtılmış deney: `SessionStart` ve `PreInvocation` alt dizinden tetiklendi), S-90 sözleşmesiyle uyumlu.

**S-94: `devret --to agy` (2026-11-23, 0.39.0).** İstek: agy de Claude Code/OpenCode gibi devir hedefi ve kaynağı olsun. Hafıza bağlantısı S-90 ile zaten vardı (kart, kapı, tur sonu); eksik olan devirdi. Karar: aynı deterministik komut (S-44), yeni hedef `agy`. Güvenlik tabanı agy-alt sarmalayıcısıyla aynı: her modda `--sandbox` + yıkıcı komut deny listesi (`AGY_DENY`); deny tek başına koruma değildir (bash -c ile dolanılır), asıl sınır sandbox'tır (yazma çalışma dizini + /tmp; 2026-11-23 sınaması: dışarı yazma salt-okunur dosya sistemi hatasıyla düştü). Mod eşlemesi canlı ölçümle seçildi: `oku` = `plan` (başsızda dosya ve kabuk yok, ölçüldü), `yaz` = Auto (varsayılan). `accept-edits` reddedildi: başsız `-p`'de her kabuk komutunu `denied_actions` ile reddediyor (ölçüldü), `yaz` işi yapamazdı. Model izin listesi bellek'e GÖMÜLMEDİ: hangi agy modellerinin kullanılacağı kullanıcıya özeldir, yayımlanacak motorda yeri yok; `--model` verilmezse agy'nin kendi varsayılanı çalışır. Bilinen sınır: agy 1.5.14 Auto modu çalışma alanı dışındaki dosyaları onaysız OKUR (devirde de); Claude/OpenCode devirleriyle aynı düzey, ayrı karar konusu. Öldürücü testler: `test_devir.Agy`.

**S-95: kural geçmişten önce; gece bakımı proje kartlarını görür (2026-11-23, 0.39.1).** Bulgu: `doctor` günlerce "kart taşıyor" dedi, gece bakımı (S-86) her gece çalıştı ama düzeltmedi. İki neden ölçüldü. (1) Gece yalnız global karta bakıyordu; uyarının büyük kısmı proje kartlarından geliyordu (`bellek` kartında 7 sığmayan, globalde 2). (2) Gece bakımı yalnız tam yineleneni arşivler ya da tek projelik dersi taşır; sığmayanların hepsi geçerli ve farklıysa model "tut" der, karar önbelleğe girer, taşma kalır. Bu tasarım gereğidir (yanlış arşiv, kullanıcı kuralını kaybettirir); taşmanın asıl nedeni bütçe dağılımıydı: 1. turda geçmiş bölümleri paylarını doldururken kurallar dışarıda kalıyordu. Karar: geçmiş bölümleri 1. turda yalnız en yeni öğe (taban); kalan pay 2. turda tercih/derslerden sonra. Gerekçe: kart "apply these" bölümleri için vardır; geçmiş "history only"dir ve recall ile gelir. Reddedilen: bütçeyi büyütmek (Claude Code kanca tavanı 10.000, S-65); açık işleri de kısmak (eyleme dönük, tarihli). Bedel ölçüldü: proje kartında 1-2 eski karar ve en çok 3 açık iş kartta görünmez. Öldürücü testler: `test_recall_inject.RulesBeforeHistory`, `test_kartbakim.ProjeKartiTasmasi`.

**S-96: geliştirme modu, olay tetikli (2026-11-24, 0.40.0).** İstek: obra/superpowers'tan bellek'e yarar bir şey; yazılım geliştirirken kendiliğinden açılan bir mod. İnceleme: superpowers her oturuma "en ufak ihtimalde beceriyi yükle" diyen bir giriş metni enjekte eder ve süreç becerilerini (beyin fırtınası, plan, TDD, inceleme, `verification-before-completion`) model kararıyla tetikler. bellek'te kart, sıkıştırma sonrası yeniden enjeksiyon ve Stop kapısı zaten vardı. Karar: tetikleyici model tahmini ya da anahtar sözcük değil OLAY: vault dışı bir git deposundaki ilk kod dosyası düzenlemesi (PostToolUse). O tura bir kez kısa protokol girer; depo kayıtlı projeyse ve oturum kapsamı başkaysa o projenin kendi kapsamlı ders/tercihleri de gelir (bulgu: OpenChamber oturumları vault'ta açılır, kapsam `global` olur, proje dersleri kartta hiç görünmüyordu). Tur sonu test kapısı: son test komutundan sonra kod düzenlemesi varsa bölüm başına bir kez (bölüm = test sonrası ilk düzenleme; anahtar sayaçtır, zaman damgası aynı saniyede iki bölümü eşitliyordu, test bunu yakaladı). Claude/Codex'te engeller, OpenCode'da sonraki tura not. Test komutu Claude'da `transcript_path` dökümünden okunur (son 4 MiB; PostToolUse matcher'ına `Bash` eklemek her kabuk çağrısına bir kanca süreci ekleyecekti); Codex'te PostToolUse zaten `Bash`'i görür; OpenCode eklentisi yalnız test kalıbına uyan komutu yollar (kalıp Python ile birebir, test denetler). agy'de PostToolUse çıktısının bağlam taşıdığı doğrulanmadığı için protokol sonraki turun başında gelir; test kapısı agy ve diğer hostlarda yok (test komutu kancaya gelmez, her tur yanlış alarm olurdu). Reddedilen: superpowers'ı olduğu gibi kurmak (her oturuma sabit giriş metni ve zorunlu beyin fırtınası/worktree adımları token maliyeti ve kullanıcı kurallarıyla çakışma), anahtar sözcükle mod tahmini (yanlış pozitif/negatif ölçülemez), protokolü her tura koymak (önbellek ve bütçe). Kapatma: `prefs.json` `"gelistirme": false`, `BELLEK_GELISTIRME=0`. Canlı kanarya (Claude Code 2.1.330, Haiku 5.5, geçici vault ve geçici git deposu): (1) protokol PostToolUse `additionalContext` ile girdi, model mevcut testi bulup koştu, kapı haklı olarak susdu; (2) "komut çalıştırma" denince test kapısı engelledi, model düzeltmenin doğrulanmadığını açıkça söyledi. Kanarya iki hata buldu, ikisi düzeltildi ve testle kilitlendi: döküm araç çağrılarını `api-request-blob` satırlarında sonradan yineliyor (yalnız `assistant` satırları okunur); engellemeden sonraki Stop `stop_hook_active` taşıdığı için ayrı engellenen test hatırlatması o turun "kayıt yok" kapısını yutuyordu (ikisi tek engellemede birleşir; 3. kanaryada ikisi birlikte geldi). Öldürücü testler: `tests/test_gelistirme.py` (20), `test_adapters.NodeAdapters.test_opencode_v2_gelistirme_modu` (eski eklentide kırmızı). OpenCode 2.3.2 canlı kanaryası (`opencode run`, deepseek-v4.1-flash): ilk düzenlemede `dev_mode_on`, tur sonunda `dev_test_gate` ve `stop_gate_block` birlikte; protokol `bellek-gelistirme` girdisiyle girdi.

**S-96 ek (2026-11-25, 0.40.1): eski eklenti, yeni motor.** OpenCode eklentisi (JS) sunucu açılışında belleğe yüklenir; kanca her olayda motoru (Python) yeni süreçle çağırır. Bu yüzden 0.20-0.39 arası güncellemeler (yalnız Python; eklenti en son S-74'te değişti) yeniden başlatmasız etkili oldu; 0.40.0 eklentiyi de değiştirdi. Ara durumda yeni motor düzenlemeleri izliyor, eski eklenti test komutlarını yollamıyordu: her tur yanlış "test koşmadı" notu. Karar: yeni eklenti yüklerine `plugin_dev` işareti; işaret yoksa OpenCode'da test izi tutulmaz. Öldürücü test: `test_gelistirme.TestKapisi.test_eski_opencode_eklentisi_yanlis_alarm_vermez` (düzeltmesiz kırmızı).

**S-97: agy başsız mod sınırları ve üçüncü taraf kota (2026-11-25, bilgi notu; kod değişmedi).** Canlı ölçüm (`agy -p`, `--sandbox`, `--output-format json`, Claude Opus 5.5 medium, aynı salt-okuma denetim görevi, bir Google AI Pro hesabı). (1) `--mode plan` (devir `oku`) başsızda ilk kabuk çağrısını reddeder; model kabuğa başvurursa tur orada biter (7 sn, yanıt tek giriş cümlesi, `denied_actions: Bash`). Dosya araçlarıyla okunabilecek işlerde sorun değil; komut gerektiren denetimde `oku` yetmez. (2) Auto mod (devir `yaz`) da onay isteyen araçları başsızda kendiliğinden reddeder; model kendi başına `RunWorkflow` seçince tur 27 sn'de boş yanıtla bitti. Görev metninde "workflow/alt ajan kullanma, doğrudan çalış" demek ve gereken komutları `--settings` içinde `permissions.allow` (ör. `command(grep)`) ile açmak bunu aştı. devir bu iki durumda `denied_actions`ı zaten raporlar (`bellek/hosts/devir.py`). (3) Üçüncü taraf (Claude/GPT) modeller agy'de Gemini'den ayrı bir havuzdan harcar ve bu havuz küçüktür: uzun denetim 164 sn'de ~313K önbelleksiz + ~3,4M önbellekli token harcadı, 5 saatlik pencere %90'dan %0'a, haftalık %95'ten %50'ye indi ve iş `RESOURCE_EXHAUSTED (429) Third-party quota reached` ile raporsuz kesildi (devir `status != SUCCESS` hatasını raporlar). Rakamlar plana, zamana ve modele göre değişir; kural değil gösterge. Sonuç: ağır işten önce `agy -p "/usage"` ile kalan okunur (çalışma dizini vault dışında olmalı); uzun işte kesilme sonucu kaybettirir. (4) Model listesi hızla değişir (sağlayıcı bazı modelleri belirli tarihte kaldırıyor): bellek model kimliği sabit yazmaz, seçim kullanıcıya ve canlı `agy models` listesine bırakılır.

**S-98: konu katmanı (2026-11-26, 0.41.0).** Bulgu: S-95'ten üç gün sonra `doctor` yine "kart taşıyor" dedi (tercihler +3, dersler +1). Ölçüm: 24 aktif tercihin hepsi global, toplam 3.514 karakter; yarısı tek bir araç, hesap ya da projeye ait (bir CLI aracı 5, bir model sağlayıcısı 5, bellek deposu 3, birkaç proje ve web hesabı). Bütçe büyütülemez (S-65, S-71: 8400 + kuyruk + bildirim = 9720 kanca tavanı). Her yeni duruma bağlı tercih kartı biraz daha doldurur; arşivle temizlik (S-76, S-95) geçicidir. Kullanıcı isteği: "Kartı temizleme belleği iyileştir"; seçenekler (konu katmanı / sıkışık dizin satırı / model özetiyle birleştirme) sunuldu, konu katmanı seçildi. Karar: tercih ve derse isteğe bağlı `topic` (kapsam adı biçimi). Kart konusu kapsamla eşleşmeyen (`scope == topic` ya da `scope` `topic-` ile başlar) konulu kaydı basmaz, sayısıyla tek `Topics:` satırına indirir; bu kayıtlar "sığmadı" sayılmaz (doctor taşması yalnız çekirdek). Tur başı: mesajda konu adıyla BAŞLAYAN sözcük varsa (`fold_tr`, Türkçe ek ve bitişik biçim: agy'de, webappdev) o konunun etkin kayıtları recall'dan ÖNCE ve tam enjekte edilir, kalan bütçe recall'a gider; oturumda enjekte edilen tekrar gelmez (aynı `injections` tablosu). Konu atama kaydı yeniden yazar (`supersedes`): metin, kaynak, alıntı, yazar ve `valid_from` birebir kopyalanır; kullanıcının sözü olan kayıt kullanıcının sözü kalır (yeni iddia yok, yalnız konu). Konu otomatik ATANMAZ: `konu oner` kayıtlı konu ve proje adlarından öneri üretir, atama ajan ya da kullanıcı komutudur (yanlış konu çekirdek kuralı karttan düşürürdü). `topic` içerik özetine girer (aynı metin + konu yeni içerik; konusuz eski kayıtların özeti değişmez). Reddedilen: sıkışık dizin satırı tek başına (ajan kural metnini görmez, satır büyür); model özetiyle birleştirme (anlam kayması, kullanıcının sözü bozulur); anahtar sözcükle otomatik konu (genel kural, ör. "alt ajan istekleri tek tek", yanlışlıkla konulu olurdu). Bedel: konulu kural, konu adı mesajda geçmeden ve proje kartı dışında yalnız dizin satırında görünür; adı geçmeyen dolaylı bağlamda (ör. "gemini modeli seç") sözcüksel recall'a kalır. Öldürücü testler: `tests/test_konu.py` (17; düzeltmesiz 13 kırmızı).

**S-99: bağımsız beyin fırtınası denetimi (2026-11-26, 0.41.1).** İstek: agy (gemini-4-neon-medium, salt okuma, `--sandbox`) ile beyin fırtınası yapıp olası sorunları ve gerçek eksikleri bulmak, düzeltmek. agy 12 bulgu iddia etti (~317K token); her biri kodla okundu, kabul edilenlerin hepsine düzeltmesiz kodda kırmızı olan test yazıldı (`tests/test_s99_denetim.py`, 14 test; düzeltmesiz 13 kırmızı, 1 negatif koruma testi). Kabul (9): (1) `gelistirme.project_rules` `index.validity` ile süzmüyordu: geçersiz kılınmış/itirazlı/arşivli/unutulmuş kural "apply these" diye giriyordu (S-58 "bütün okuyucular validity ile süzer" ilkesine aykırı); (2) `shellgate._gh` bitişik pflag kısa bayraklarını (`-XDELETE`, `-ftitle=x`, `-Fbody=@f`) görmüyordu; (3) `shellgate._git` bitişik `-C/yol`, `--work-tree` (çalışma ağacı vault ise depo başka yerde olsa da vault dosyaları yazılır), betikte `export`'lu ve satır içi `GIT_DIR`/`GIT_WORK_TREE` atamalarını görmüyordu (`_unwrap` satır içi atamayı atıyordu; artık git çağrısının bağlamına geçer). Kabuk kapısı yine en iyi çabadır (S-90 c); bunlar ucuz ve kesin kapanan deliklerdi; (5) agy PreInvocation'da kart yedek yolu durumu diskten yeniden yükleyince `agy_turn` siliniyordu: ikinci kanca kaydı aynı turu yeniden işliyordu; (6) `_stop_out` agy'de `agy_note`'u eziyordu: aynı turun PostToolUse'unun sıraya koyduğu geliştirme protokolü kayboluyor, `dev_repos` işaretli olduğu için oturumda bir daha gelmiyordu; artık eklenir; (7) `prompt_context` bütçeye sığmayan konulu kuralı saymıyordu (D6 "sığmayan işaretlenir"); `topics_omitted` istatistiği ve "+N" kuyruğuna katılır; (8) `konu ata` kısa kimliği çözmüyordu; `konu oner` proje takma adlarını (mutlak klasör yolları) konu adayı sayıyordu: aday kümesi artık yalnız `SCOPE_RE`'ye uyan adlar; (9) `session._norm` `casefold` Türkçe İ'yi iki kod noktasına açıyor, I/ı'yı ayırıyordu: alıntı doğrulaması "İngilizce" sözünü "ingilizce" alıntısıyla eşleştiremiyordu; i ailesi (İ, I, ı, i) tek biçime iner (hafif gevşeme: ı/i ayrımı alıntı eşleşmesinde yok sayılır; anlam değiştiren örnek bulunmadı); (12) `views.save_prefs` mod değişiminde dosyayı `{"mode": …}` ile değiştirip `gelistirme: false`'u siliyordu; artık yalnız `card_chars`/`recall_chars` sıfırlanır. Ret: (4) "indeks ilk kurulurken yarış, boş kart": düzeltme denendi ama eski kodda bile yeşil kalan test yazılabildi; boş indeksi `connect` sürüm satırıyla açar, `build_card`/recall `catch_up` ile eksik notları indeksler, zarar gösterilemedi; her kancaya ek `is_built` açılışı maliyeti için geri alındı. (10) "`(?i)` Türkçe `İ`'yi yakalamaz, `ŞİFRE=…` sızar": yanlış, Python `re` `(?i)` ile `ŞİFRE` `şifre` kalıbına eşleşir; `secretscan.scan("ŞİFRE=hunter2abc")` `password_assign` döndü. (11) "test kalıbı `git commit -m 'fix pytest'`te de eşleşir": doğru, ama kalıbı komut konumuna daraltmak `cd x && timeout 900 python3 -m unittest …` gibi gerçek test çağrılarını kaçırma (her tur yanlış alarm) riski taşır ve OpenCode eklentisiyle eşzamanlı değişiklik ister; yanlış negatifin bedeli yalnız bir hatırlatmanın atlanmasıdır. Bilinçli ödünleşim, değiştirilmedi.

**S-100: hata raporu (2026-11-29, 0.42.0).** İstek: bellek herkese açılınca kullanıcılar hata alınca GitHub'dan destek alabilsin; ajan hata görünce hem çözmeyi denesin hem kişisel bilgisiz bildirim hazırlasın; ama bu normalde bağlamda olmasın. Karar: (1) Kayıt yeri `.index/hatalar.json` (git dışı): hata makineye özgüdür, yedeğe/öteki cihaza gitmez; `.index` silinirse kayıp kabul edilir. (2) Bağlam yalnız olay anında: kart/AGENTS.md/beceri metni eklenmedi; not yeni (ajana duyurulmamış) açık hata varken tur ya da oturum başı bağlamına bir kez girer, CLI çöküşünde stderr'dedir. Hata yokken tur başına maliyet bir `stat`. (3) Gönderimi kullanıcı yapar: önceden doldurulmuş issue bağlantısı; motor `gh issue create` ya da REST ile issue açmaz. Gerekçe: dışa yayın geri alınamaz, belirteç gerektirmez, taslak kullanıcının gözünden geçer (S-61 "ağ yazımı insan onaylı" ilkesiyle uyumlu). (4) Parmak izi satır numarası içermez: küçük düzenlemede aynı hata aynı kimlik; ters yönde iki farklı hata aynı işlev zincirinde aynı türdeyse birleşir (kabul). (5) Yalnız beklenmeyen istisna kaydedilir; CLI'nin bilinçli yakaladığı `OSError`/`ValueError`/`KeyError` (kullanıcı hatası, eksik dosya) kaydedilmez. (6) Temizlik en iyi çabadır: istisna iletisi serbest metindir; bilinen kişisel desenler ve uzun tırnaklı metin çıkarılır, kalan kullanıcıya gönderim öncesi olduğu gibi gösterilir. (7) Aynı hata araması anonim (belirteç gönderilmez), yalnız parmak izini taşır, 4 sn zaman aşımlı; ağ kodu `github.py`'de, `hatarapor` ağsız (D2 statik testi). *Öldürücü:* bir taslakta yol, ad, e-posta ya da not içeriği görülürse temizlik yetersizdir; aynı hata her turda yeniden duyuruluyorsa not kapısı bozuktur. Bağımsız denetim (agy gemini-4-neon-xhigh, salt okuma, 13 bulgu): 1-3, 5-13 kırmızı testle (`tests/test_hatarapor.Denetim`) doğrulanıp düzeltildi; en önemlisi 8: not oturum başı kartına eklenince 10.000 karakterlik kanca tavanını aşıp sondan kesiliyor ve "duyuruldu" diye yanıyordu, artık yalnız tur bağlamında ve bağlam kurulduktan sonra. Kısmen kabul (4): `cli.main`in genel `except KeyError` yakalayıcısı gerçek `KeyError` hatalarını da "bulunamadı" sayıp kayda almaz; onu daraltmak bütün komutların bilinçli "bulunamadı" yollarını değiştirir, bu sürümde yapılmadı (bilinen sınır). `bellek hata` kendi arama hatası için ayrı tür (`HataBulunamadi`) kullanır. İkinci tur (aynı model, düzeltmeler üzerinde): `VERDICT: APPROVE`; kalan düşük bulgular (bayt repr'i, Windows not yolu, parola ifadesi, kaçışlı tırnak) kırmızı testle kapatıldı.

**S-101: gizli bilgi desenleri, dış örnek kümesiyle ölçüldü (2026-11-29).** İstek: iki açık kaynak ajan çalışma alanı (nightly-labs/openbot, CopilotKit/openbot) incelendi; CopilotKit'in `shared/redaction-cases.json` örnek kümesi (MIT, 76 örnek, 48'i gizli içerir) `secretscan.scan` üzerinden geçirildi: 23/48 yakalandı, 0 yanlış alarm. Kaçanların çoğu o projeye özgü kimlik/yol biçimleri ve e-postalardı (bellek'te e-posta bilinçli olarak kayda girebilir, gizli değildir; yayın denetimi `gizlilik` ayrı bakar). Gerçek açıklar kapatıldı: `bearer_token` (`Bearer` + rakamlı ≥16 karakter), `oauth_url_secret` (URL'de `?code=`/`access_token=`/`id_token=`/`refresh_token=` ≥8 karakter), `session_cookie` (yalnız `Cookie:`/`Set-Cookie:` satırında oturum/kimlik adlı çerez), `env_key_assign` (büyük harfli `…_KEY` adına rakamlı ≥16 karakter değer), `secret_hex` (`secret`/`token`/`gizli anahtar` + ≥32 hex), `password_assign` tırnaklı kısa/boşluklu değer (`SECRET='two words'`) ve tırnaklı yer tutucuyu (`parola='<yok>'`) geçirir, `jwt` imzası ≥6 karakter. Yeni desenler sezgiseldir, `PRECISE`'a girmez: kaynak kod/test verisi taramasında (filescan `kesin`) kullanılmaz. Sonuç: 33/48, yanlış alarm 0; canlı vault'un 804 notunda yeni ret 0; depo dosyalarında `level_for` düzeyinde yeni isabet 0. Kalan 15 kaçak bilinçli: biçimsiz rastgele kimlikler (`Kd8fJ2…`), yol içindeki kimlikler, e-postalar, adı gizlilik belirtmeyen çerez (`openbot-relay=…`). Kod alınmadı; örnekler testte parçalı birleştirilerek kullanıldı. *Öldürücü:* `test_secretscan.Scanner.test_s101_*` (düzeltmesiz kodda ikisi kırmızı).

**S-102: unutulan olgu otomatik yeniden içe alımda geri gelmez (2026-11-29).** Fikir CopilotKit/openbot bellek API'sinden: kaynaktan okunmuş olgu unutulursa kaynak yeniden senkronlandığında geri gelmez. Bulgu (kırmızı testle): S-58'de `find_content_hash` unutulmuş kaydı bilerek atlar (kullanıcı aynı metni yeniden yazabilsin); ama aynı yol `import-vault`, `backfill`, kanca ve gece yazımlarında da geçerliydi: içe alınıp unutulan olgu aynı kaynak yeniden okununca yeni ve ETKİN kayıt olarak dönüyordu. Karar: `authored_by` `import`/`hook`/`night` ise içerik özeti unutulmuş bir kayıtla eşleşen yazım no-op olur (`aynı içerik unutulmuş; otomatik yol geri getirmez`); `agent`/`user` yazımı S-58'deki gibi serbest. Eşleşme içerik özetiyledir (`authored_by` özete girmez), yani aynı metin ve aynı kaynak; kaynağı değişen içe alım yeni içerik sayılır. Bilinen sınır: `unut --tamamen` `notes_meta` satırını sildiği için özet kalmaz, o kayıt yeniden içe alımda dönebilir; tombstone'a özet yazmak S-58'in "tombstone içeriği taşımaz" ilkesini gevşetirdi, yapılmadı. *Öldürücü:* `test_unut.UnutYenidenIceAlim` (düzeltmesiz 4 kırmızı alt test).

**S-103: önbellek soğumadan sıkıştırma (2026-11-29, bilgi notu; kod değişmedi).** Fikir nightly-labs/openbot'tan (`cache-expiry-compaction.ts`; lisans PolyForm Noncommercial, kod alınmadı): oturum boşta kalınca, önbellek ömrü ≥1 saat ve bağlam ≥200K ise, ömrün %90'ında oturum önbellek SICAKKEN sıkıştırılır. Maliyet modeli (Anthropic oranları: 1 saatlik önbellek yazımı 2×, okuma 0,1×, çıktı 5× girdi; C = 200K bağlam, özet S ≈ 30K, özet çıktısı ≈ 8K; birim "girdi eşdeğeri token"): (a) bugünkü yol: 54. dk pingi 0,1C = 20K; kullanıcı pencere bittikten sonra dönerse soğuk yeniden yazım 2C = 400K, sonra tur başı 0,1C = 20K. (b) Soğumadan sıkıştırma: sıkıştırma okuması 0,1C = 20K + özet çıktısı 8K×5 = 40K; dönüşte 2S = 60K yazım, sonra tur başı 0,1S = 3K. Toplam ön maliyet ~120K'ya karşı 400K, sonra her turda ~17K kazanç. Kullanıcı hiç dönmezse ~60K boşa gider; özet kayıplıdır (S-62/3). (c) bellek devriyle yeni oturum: ~20K kart, 2×20K = 40K yazım; en ucuz yol ama sohbetin kendisi taşınmaz, yalnız hafıza taşınır. Sonuç: (b), aynı oturuma uzun moladan sonra dönülüyorsa (a)'dan açıkça ucuzdur; dönülmeyecekse (c) en iyisidir. **Neden bellek'te uygulanmadı:** sıcak tutma zamanlayıcısı OpenChamber sunucusundadır (`session-warming/runtime.js`, opencode `POST /session/:id/generate` ile pingler), ayrıca Claude Agent oturumunun bağlamını Claude Code tutar (S-62/2: opencode sıkıştırması ona uygulanmaz). Bu kurulumda ömrü ≥1 saat olan tek sağlayıcı Claude Agent'tır (barındırılan sağlayıcı ~10 dk, S-62/4). Yani uygulama yeri OpenChamber olur: son pingin yerine ("pencere bitiyor ve bağlam büyük" ise) sıkıştırma komutu göndermek. Claude Agent'ın dışarıdan gelen sıkıştırma isteğini (Claude Code `/compact`) kabul edip etmediği DOĞRULANMADI. Abonelik limitinin önbellek okuma/yazma ağırlıkları yayımlanmıyor; oranlar API fiyatından varsayıldı (belirsiz). Açık iş S-62 ölçümüyle birlikte değerlendirilir.

**S-104: ses modeli 2 saat kullanılmazsa RAM'den çıkar, sonraki istek yeniden yükler (2026-11-30, 0.45.0).** Kullanıcı: "canlı bellekte ses modeli her zaman açık kalacak şekilde bırakmıştık onu 2 saat kullanılmaz ise ram tasarrufu için kapanan sonraki ilk istekte yeniden RAM'e yüklenip cevap vericek ardından 2 saatlik süre tekrar başlayacak şekilde ayarla". Önce süreç içi çözüm denendi: modeli `_tts = None` yapıp `gc.collect()` + `malloc_trim`. Canlı ölçüm (gerçek venv, 1 dk boşta): RSS 368 MB → 343 MB, yani yalnız ~25 MB geri geldi; torch'un yüklü .so eşlemeleri ve C++ durumu süreçte kaldığı için süreç içi atma "RAM tasarrufu" sağlamıyor. Bu yüzden model ayrı bir `--worker` sürece taşındı: ana sunucu her zaman dinler ve ~25 MB tutar; çalışan ilk ses isteğinde açılır, istek 4 bayt uzunluk + JSON çerçevesiyle gider, ses çalışanda kodlanır (mp3/wav) ve 4 bayt başlık + gövde olarak döner. Son kullanımdan `--idle-minutes` (varsayılan 120) sonra çalışan kapatılır; sonraki istek onu yeniden açar ve süre baştan başlar. Ölçüm (bu makine): ana süreç 24-25 MB (öncesi servis 506 MB), çalışan 356-368 MB, boşta kapanınca çalışan yok; ilk istek 3,07 sn (torch+model yükleme dahil), boşta kapanmadan sonraki ilk istek 3,63 sn, sıcak istek ~0,31 sn; ana süreç öldürülünce çalışan da kalmıyor (stdin EOF). `/health` ve `bellek ses durum` modeli yüklemez; `loaded` ve `idle_minutes_left` gösterir. Çöken çalışan aynı istek için bir kez yeniden açılır (`WorkerGone`); çalışanın bildirdiği üretim hatası (`WorkerError`) 500 döner ama çalışan ayakta kalır ve çerçeve her durumda tüketilir (yoksa sonraki istek kayar). Reddedilen: süreç içi atma (ölçüldü, ~25 MB); systemd socket activation ile süreci tamamen kapatma (birim/soket göçü ve elle `--servissiz` kurulumda kırılma; çalışan çözümü birim değişikliği istemez ve elle başlatmada da çalışır); her istekte yeni süreç (sıcak istek 0,3 sn iken her istek ~3 sn öderdi). *Öldürücü:* `tests/test_ses.py` `Lifecycle` (eski sunucuda kırmızı: `_worker`/`maybe_unload` yok) ve `tests/fake_ses_worker.py` ile gerçek alt süreç üzerinden çerçeve sınaması.

**S-105: salt okunur ders ve karar denetimi (`bellek ders denetle`, `bellek karar denetle`) (2026-12-02).** İstek: etkin derslerin gerçek test/kural kanıtına bağlı kalması ve kaldırılan komut/özellikleri anlatan bayat kararların mekanik olarak görünmesi; hiçbiri `notes/` altına yazmadan ve ağa çıkmadan. Karar: (1) `bellek ders denetle` her etkin `lesson` kaydını dört sınıftan birine ayırır (`kanitli`, `kapsam_disi`, `kanit_kayip`, `kanitsiz`); `notes/` altındaki başka bir hafıza notu döngüsel kanıt olduğundan kanıt sayılmaz; `kapsam_disi` yalnız isteğe bağlı `.bellek/ders-esleme.json` içinde boş olmayan `gerekce` ile verilir; temel çizgi türetilmiş `.index/ders-baseline.json` dosyasında tutulur (`--baseline-yaz`, D13/D14) ve çıkış kodu yalnız `kanitsiz + kanit_kayip` temel çizgiyi aşarsa 1 olur. (2) `bellek karar denetle` etkin, durum eylemi olmayan karar kayıtlarını yalnız mekanik olarak doğrulanabilen somut referanslara göre (`guncel`/`suphe`/`denetlenemez`) sınıflandırır ve her zaman 0 döner: dinamik `argparse` içgörüsü (`cli.build_parser()` + `extra_parsers()`), ters tırnaklı dosya yolları (motor/vault/proje kökleri), ters tırnaklı `--bayrak`lar, motor deposundaki `docs/DECISIONS.md`'den koşu başına tek geçişte dizinlenen `S-NN` tasarım kayıtları (bilinmeyen numara veya sonraki bir kayıtta/ekte ortak Türkçe+İngilizce `KALDIRMA_ISARETLERI` belirteciyle aynı cümlede ya da kaldırma başlıklı kaydın ilk paragraf cümlesinde anılan kimlik `suphe` olur; belirteçsiz uzatma eki `guncel` kalır) ve `CHANGELOG.md` sürüm başlıklarına karşı `bellek X.Y.Z` / `vX.Y.Z` anmaları. Kendi karar cümlesinde aynı belirteç sabitinden bir kaldırma sözcüğü geçen eksik komut/yol/bayrak veya bayat `S-NN`, kaldırmayı belgelediği için `kaldırıldığı yazılı` notuyla geçerli sayılır. (3) `doctor` yalnız sayısal tek bir bilgi satırı basar (fail-open, karta girmez); `bellek-doktor` becerisi insan onaylı `--supersedes`/`dispute` akışını tarif eder. Reddedilen: LLM ile düz metin yargısı (D2, deterministik değil); sabit komut listesi (CLI ile kayar); `notes/` altına durum damgası yazma (D14); hafıza notunu ders kanıtı sayma; denetim özetini oturum kartına ekleme (bütçe tavanı). Bilinen sınır: `S-NN` bayatlığı cümle içi belirteç eşleşmesine dayanır; uzun cümlelerde başka bir öğeye ait `yerine` sözcüğü nadiren yanlış alarm üretebilir, açık belirteç taşımayan dolaylı değişiklikleri yakalamaz. *Öldürücü:* `tests/test_denetle.py` (20 test: D14 statik + `open`/`os.open` kancalı salt-okunur testi, döngüsel `notes/` kanıt reddi, dinamik `argparse` içgörüsü, sahte `DECISIONS.md`/`CHANGELOG.md` ile `S-NN`/ek/sürüm/kaldırma-farkındalığı/cümle-bölme ve tek okuma testi).

**S-106: oturum kartında bekleyen dikkat satırı (2026-12-02).** Bulgu: gece turu `proposals/` altına öneri bırakıyor ama kimseye haber verilmediği için gerçek vault'ta 14 açık öneri fark edilmeden birikmişti. Karar: oturum başı kartına yalnız eylem gerektiren bir durum varken tek, kısa bir İngilizce satır (`Attention: … Tell the user once and ask before acting.`, ≤200 karakter) girer: açık öneriler (`proposals/*.md`, `.expired/` hariç), temel çizgi varsa onu aşan ders sorunları (`kanitsiz+kanit_kayip > baseline`) ve şüpheli kararlar (`suphe > 0`). SessionStart ucuz kalır: ders ve karar sayımları her kart kuruluşunda DEĞİL, aralıkta en çok bir kez koşan `night.run` içinde hesaplanıp türetilmiş `.index/dikkat.json` dosyasına (0600, atomik, git dışı) yazılır; kart `denetle` modülünü hiç çağırmaz, yalnız bu dosyayı okur ve `proposals/` dizinini listeler (eksik dosya sessiz; bozuk dosya fail-open + `failopen_total` `where="card:dikkat"`). Bütçe ve öncelik: `card_budget_chars` içinde sayılır (S-65/S-88/S-95/S-98 kanca tavanı değişmez); kural ve tercihler önceliklidir — biri bile sığmadıysa ya da yer yoksa satır düşer, `Card.attention_omitted` işaretlenir ve `omitted_total` ile sayılır. Yalnız oturum başı kartındadır (tur başı `prompt_context`'te yok). `prefs.json` `"dikkat": false` (`bellek prefs --dikkat off`) kapatır (varsayılan açık); `doctor` bilgi satırını korur. Reddedilen: kart kuruluşunda canlı `denetle` koşmak (SessionStart gecikmesi); tavanı büyütmek (host kesmesi). *Öldürücü:* `tests/test_dikkat.py` (14 test: öneri, şüpheli karar, temel çizgi üstü/altı/yok ders, boş durum, prefs kapalı, bozuk `.index/dikkat.json` fail-open sayacı, dolu kartta satırın düşüp kuralların kalması, `night.run` yazımı, `denetle` işlevlerinin kartta çağrılmaması, yalnız SessionStart).

**S-107: taze kurulumda hazır ve otomatik varsayılanlar (2026-12-02).** Proje sahibi kararı (2026-12-02): bellek kurulduğu anda ek elle ayar istemeden hazır ve otomatik çalışsın. Kararlar: (1) **Kısa kimlikler (`[@xxxx]`) varsayılan AÇIK** (S-88'deki varsayılan kapalı seçiminin yerine geçer): `views.load_prefs` ve `inject.short_ids_enabled` açıkça `"short_ids": false` yoksa `True` döner (`bellek prefs --short-ids off` hâlâ kapatır); kart, tur başı recall/konu bağlamı (`inject.prompt_context`) ve geliştirme modu proje kuralları (`gelistirme.project_rules`) tutarlı biçimde kısa kimlik basar (`doc:` serbest belgeleri tam kimlikte kalır; `show`/`dispute`/`archive`/`restore`/`unut`/`task`/`konu` hepsini çözer). (2) **Vektör araması kurulumda varsayılan AÇIK (`setup --vektor`)**: CPU kurulumu (GPU yok; ölçülen disk ayak izi 232 MB venv + 219 MB model = 451 MB; ~66 MB pip paketi + ~183 MB model aktarımı). Çevrimdışı/venv/pip/disk hatasında `setup` yine 0 döner, yarım venv/model önbelleğini temizler, `failopen_total` (`where="setup:vektor"`) sayar ve neden + `./bellek vektor kur` yeniden deneme satırını basar; recall sözcüksel olarak fail-open sürer. (3) **Global köprü kurulumda varsayılan AÇIK (`setup --global`)**: yalnız makinede kurulu bulunan host CLI'leri (`claude`, `codex`, `opencode`, `agy` — PATH'te ikili ya da ayar klasörü mevcut) için `.bak` yedeğiyle köprü kurar, kurulu olmayan hostlara dokunmaz, köprülenen hostları ve `bellek install --host <host> --global --uninstall` geri alma komutunu basar (`agy` köprüsü mevcut `--bridge` ve yabancı kanca koruma kurallarını korur). (4) **Gece LLM denetimi (`bellek gece kur|durum|kaldir`) kurulumda sorulur, model/uç nokta verilene dek KAPALI kalır**: ayar ve anahtar yalnız `~/.config/bellek/` altında `0600` dosyaya (`gece.env`, `gece.json`, `--key-env` ile `llm.key`) yazılır, vault'a asla girmez; `llm.py` değişkenleri ve varsayılan modelleri korunur (`BELLEK_LLM_MODEL` sohbet/kart modelini seçer). Linux + `systemctl --user` varsa günlük user service + timer (varsayılan `03:30`, `Persistent=true`) kurulur; yoksa `zamanlayici: yok` ve elle komut basılıp 0 dönülür. Başarısız `night --llm` koşusu `.index/gece-durum.json` ve `.index/dikkat.json` (`gece_hata: true`) üzerinden sonraki oturum başı Attention satırında `nightly LLM review failed (\`./bellek gece durum\`)` diye görünür. **Neden hâlâ isteğe bağlı kalanlar:** gece LLM denetimi kayıt metinlerini dışarıdaki bir modele gönderir ve kullanıcının uç nokta/model/anahtar seçmesini ister; GitHub yedeği kullanıcı hesabı ve private depo onayı ister. **Reddedilen seçenekler:** kullanıcıya Adım 0'da söylemeden sessiz ağ indirmesi (INSTALL.md artık GitHub, PyPI ve Hugging Face indirmelerini açıkça yazar, kullanıcı verisi gönderilmediğini belirtir); varsayılan LLM uç noktası koymak (S-70 gizlilik değişmezi); anahtarı sohbete yapıştırtmak (`--key-env`/`--key-file` zorunlu); makinede kurulu olmayan host ayarlarına yazmak. *Öldürücü:* `tests/test_kisaid.py`, `tests/test_vektor.py` (`SetupVektorTest`), `tests/test_gece.py`, `tests/test_layout.py` (`SetupGlobalBridge`), `tests/test_install_doc.py`, `tests/test_kurulum_uctan_uca.py`.

**S-108: gece LLM denetimi için anahtarsız CLI arka ucu (`opencode` / `claude`), kanca susturma (`BELLEK_KANCA=0`) ve `setup --gece` (2026-12-03).** Proje sahibi kararı (2026-12-02, S-107 madde 4'ü genişletir): gece LLM denetimi API anahtarı istemeden, kullanıcının zaten giriş yaptığı ajan CLI'siyle (OpenCode veya Claude Code) kurulumda hazır ve AÇIK gelsin. Kararlar: (1) **CLI model arka ucu (`bellek/llm.py`, `BELLEK_LLM_CLI=opencode|claude`)**: `opencode` için `opencode run --archived --format json [--model sağlayıcı/model] <istem>`, `claude` için `claude -p --output-format json --restricted --strict-mcp-config [--model M] <istem>`. İki yargı aşaması da (ve kart bakımı `kartbakim.py`) sohbet istemiyle çalışır; CLI arka ucunda aşama 1 sağlayıcıya özgü uç noktayı ÇAĞIRMAZ — tek JSON (`{"etiket":"ayni|farkli|celiski","guven":0-1}`) ister, aşama 2 mevcut doğrulama istemini sorar; arşiv kuralı değişmez (yalnız iki aşama da `ayni` + güven eşiği geçilirse, `authored_by=night`, geri alınabilir). Kayıt metinleri `<kayit_eski>`/`<kayit_yeni>` etiketleriyle veri olarak sarmalanır ve yönerge olmadığı açıkça söylenir. JSON ayrıştırma, sıfır dışı çıkış, `is_error`/hata olayı ya da zaman aşımı (süreç grubu öldürülür) her durumda kısa gerekçeli `LLMUnavailable` üretir (fail-open, sayılır, Attention satırında görünür). (2) **Kısıtlı çalışma ve kanca susturma (`BELLEK_KANCA=0`)**: her CLI çağrısı kullanıcı önbelleği altındaki özel (`0700`) boş bir dizinde (`$XDG_CACHE_HOME/bellek/gece-cwd`, vault değil, `/tmp` değil), kapalı `stdin`, zaman aşımı, iç içe oturum değişkenleri ayıklanmış ortam ve `BELLEK_KANCA=0` ile çalışır. Her bellek kanca girişi (`cli.py`, `hook.py` `main`/`handle`, `opencode_plugin.js`, `pi_extension.ts`, `hermes_plugin.py`, taşınabilir `_bootstrap`) `BELLEK_KANCA=0` gördüğünde her olayda hiçbir şey yapmadan anında çıkar — global köprü kurulu olsa bile gece CLI çağrısı asla kart enjekte etmez, tur engellemez veya kayıt yazmaz. Claude tarafında `--restricted --strict-mcp-config` komut çalıştıran araçları ve kullanıcı/proje ayar kancalarını da yüklemez. (3) **Abonelik kotası tavanı**: `llm_cli_max_calls` (varsayılan 20, `BELLEK_LLM_MAX_CALLS` ile ezilebilir) `night.run_llm` ve `kartbakim.run_card` arasında ortak sayaçla (`llm.cli_call_budget`) uygulanır; tavana ulaşmak hata değildir (`gece_hata` yakmaz), kalan çiftler sonraki geceye kalır. (4) **Otomatik algılama ve `setup --gece`**: `bellek gece kur` `--base` olmadan önce `opencode` (PATH + kimlik deposu `opencode.db` / `auth.json` / `opencode auth list`, sır basmadan), yoksa `claude` (PATH + `claude -p --output-format json --restricted --strict-mcp-config "ping"` kısa zaman aşımıyla) algılar; `--cli opencode|claude` zorlar, `--model` model seçer; `gece durum` arka ucu gösterir; `--base` HTTP uç nokta yolu alternatif olarak aynen korunur. `setup --gece` (INSTALL.md Adım 2 varsayılanı) girişli CLI bulursa `gece kur` çalıştırır, bulamazsa 0 dönüp tek satır ipucu basar. (5) **`agy` kapsam dışı**: Google tüketici planı kullanım koşulları riski nedeniyle proje sahibi kararıyla `agy` gece arka ucuna alınmadı; otomatik algılanmaz, `--cli agy` / `BELLEK_LLM_CLI=agy` reddedilir, asla çağrılmaz. **Reddedilen seçenekler:** Claude Code'da `--bare` bayrağı (anahtarlık/OAuth oturum okumasını atladığı için abonelik girişini bozar); CLI'yi vault içinde çalıştırmak (proje kancaları/AGENTS.md/kişisel dosyalar maruz kalır); `/tmp` içinde çalıştırmak (paylaşılan alan ve geçici dizin artığı riski); kimlik doğrulaması bakmadan yalnız PATH varlığıyla zamanlayıcı kurmak (girişsiz CLI'de her gece boşa hata üretir). *Öldürücü:* `tests/test_llm_night.py` (`CLIBackend`), `tests/test_adapters.py` (`HookSilence`, `NodeAdapters.test_bellek_kanca_zero_silences_opencode_pi_and_omp`), `tests/test_gece.py` (`GeceCliAutoDetectTest`), `tests/test_install_doc.py`, `tests/test_kurulum_uctan_uca.py` (`test_setup_gece_with_fake_opencode_and_claude_e2e`).

**S-109: `bellek setup` varsayılanları (bayraksız vektör CPU, anahtarsız gece LLM, OpenChamber araç ayarları) ve GPU'nun kurulumda önerilmemesi (2026-12-03).** Proje sahibi kararı (2026-12-03, S-52'nin `setup` yasağını ve S-107/S-108'in bayrak şartını günceller): herkes için kurulum bayraksız olarak hazır gelsin; istemeyen `--no-*` ile kapatsın. Kararlar: (1) **Vektör araması (CPU) ve anahtarsız gece LLM denetimi `bellek setup`'ta bayrak istemeden varsayılan AÇIK**: opt-out bayrakları `--no-vektor` ve `--no-gece` eklendi; `--vektor` ve `--gece` geriye dönük uyumluluk için no-op olarak kabul edilir. Hata davranışı fail-open kalır (çıkış `0`, gerekçe + yeniden deneme komutu içeren tek satır, `failopen_total` sayacı). `BELLEK_VEKTOR=0` ortam anahtarı `setup` içinde de vektör kurulumunu atlayarak test/çevrimdışı ortamları indirimsiz tutar. `--global` bayrak olarak aynen kalır (`INSTALL.md` Adım 2 komutu artık `bin/bellek setup ... --global`). (2) **OpenChamber çakışan araç ayarları (S-52) `bellek setup`'ta varsayılan AÇIK**: OpenChamber ayar dosyası (`$XDG_CONFIG_HOME/openchamber/settings.json`) mevcutsa `setup` kendiliğinden `openchamber.uygula()` çalıştırır (`agentMemoryToolEnabled`, `agentMemoryDreamingEnabled`, `agentKnowledgeToolEnabled`); kurulu değilse hiçbir şey yapmaz ve özel bir satır basmaz. Değişen anahtarları, `api` ya da `dosya` + yedek yolunu (`openchamber.uygula` dosya yazımında `yedek` yolunu da döndürür) ve görmek/geri almak için `./bellek openchamber` komutunu tek satırda basar; hata fail-open'dır (`failopen_total` `where="setup:openchamber"`, çıkış `0`). `--no-openchamber` ile atlanır; `skillscan.uygula()` (S-53) `setup` kapsamına alınmaz. (3) **GPU vektör kurulumda ÖNERİLMEZ (kodda GPU algılama yok)**: S-83 ölçümü — sorgu gecikmesi 16→13 ms, sorgu başına CPU zamanı 72→11 ms, tüm kayıtları baştan gömme 19→4,7 sn, getirme kalitesi aynı (±1 vaka); bedel RAM 0,6→1,06 GB, +350 MB VRAM, disk 0,44→2,8 GB. Proje sahibi kuralı: GPU yalnız kazanç büyükse kurulumda önerilir; burada kazanç bedele göre küçük olduğu için CPU her zaman varsayılandır ve GPU yalnız isteğe bağlı elle seçim (`./bellek vektor kur --gpu`) olarak `INSTALL.md` ile `docs/vector-search(.tr).md`'de bu sayılarla belgelenir. **Reddedilen seçenekler:** kurulumda GPU algılayıp önermek (küçük kazanç + yüksek RAM/VRAM/disk ve sürücü kırılganlığı); `setup`'ta OpenChamber yoksa dosya/klasör oluşturmak; `setup` içinde `opencode.json` skill yasaklama kuralını (`skillscan.uygula`) kendiliğinden yazmak. *Öldürücü:* `tests/test_vektor.py` (`SetupVektorTest`), `tests/test_gece.py` (`GeceCliAutoDetectTest`), `tests/test_opencode_doctor.py` (`SetupOpenChamberTest`), `tests/test_install_doc.py`, `tests/test_kurulum_uctan_uca.py`, `scripts/kurulum_sinama.py`.

**S-110: HTTP yolunda aşama-2 yanıtı akıl yürütme token sınırına takılıyordu (2026-12-03).** Bulgu: zamanlanmış gece koşusunda aynı kayıt çifti art arda gecelerde (0.47.0 öncesinde de) `onay modeli: ValueError: sohbet modeli ayrıştırılamadı` verdi. Aynı istek canlı yinelendi: `finish_reason=length`, `max_tokens` 400'ün 400'ü akıl yürütmeye gitmiş, `content` boş; `temperature=0` olduğu için çift her gece aynı biçimde düşüyordu. Karar: (1) aşama 2 HTTP isteği kart bakımıyla (`chat_json`) aynı değerleri gönderir: `max_tokens` 2500, `reasoning_effort` low; kesik yanıtın iletisi bunu söyler. (2) `content` içine sızan `<think>` blokları (kapanmamış olan dahil) ayrıştırmadan önce atılır; düşünme içindeki taslak JSON yanıt sayılmaz. (3) Sabit etiketlerin yazım farkı (`aynı`, `AYNI`, `Çelişki`) etikete indirilir; başka her değer hata kalır. (4) Hata davranışı değişmedi: ayrıştırılamayan yanıt arşivlemez, yalnız o çift atlanır, öteki çiftler sorulur, sonuç önbelleğe yazılmaz; koşu yine `HATA` sayılır ve dikkat satırı yanar. **Reddedilen:** tek çift hatasını sessizce yutmak (zamanlanmış iş sessizce başarısız olamaz; önbelleğe yazılmadığı için kalıcı bir kusur ancak bu satırla görünür); boş yanıtta `reasoning` alanından etiket okumak (düşünme taslağı karar değildir). Bilinen sınır: `reasoning_effort` alanını reddeden katı bir uç nokta 4xx döner (kart bakımı aynı alanı zaten gönderiyor). *Öldürücü:* `tests/test_llm_night.py` (`HTTPConfirmReply`).

**S-111: `bellek sistem` donanım incelemesi ve tek seferlik GPU vektör değerlendirme satırı (2026-12-03).** Proje sahibi kararı (2026-12-03): kurulumda CPU varsayılanı ve GPU önermeme kuralı (S-109) korunur; kullanıcı bellek'i kullanmaya başladığında motor BİR KEZ makineye bakar, uyumlu NVIDIA GPU varken vektör araması CPU'da çalışıyorsa ajana bunun bu kullanıcı için değip değmeyeceğini araştırıp yalnız değerliyse (önce sorarak, kendiliğinden kurmadan) önermesi için tek seferlik bir satır verir. Kararlar: (1) **Salt okunur `bellek sistem [--json]` (`bellek/sistem.py`, yalnız stdlib, ağsız):** CPU model/çekirdek (`/proc/cpuinfo` + `os.cpu_count`), toplam/boş RAM (`/proc/meminfo` / `sysconf`), vault dosya sisteminde boş disk (`shutil.disk_usage`), dizüstü/pil durumu (`/sys/class/power_supply`, `scope=Device` çevre birimi pilleri dışlanır), işletim sistemi, GPU'lar (`nvidia-smi --query-gpu=name,memory.total,memory.used,driver_version --format=csv,noheader` + düz `nvidia-smi` başlığından CUDA sürümü, toplam 5 sn zaman aşımı; `nvidia-smi` yoksa `/sys/class/drm` veya `lspci` ile bulunan diğer GPU'lar `"not usable for bellek GPU vector (needs NVIDIA CUDA)"` notuyla), kurulu vektör durumu (`off`/`cpu`/`cuda`, `vektor.installed_config` + `device_of`), salt okunur aktif kayıt sayısı (`mode=ro`) ve S-83 kıyas tablosu. Linux öncelikli; diğer işletim sistemlerinde ucuzca okunamayan alanlar `"unknown"`, her alan fail-open (asla fırlatmaz). (2) **Ayrık tek seferlik tetik (`SessionStart`):** `.index/sistem.json` (türetilmiş, 0600, atomik, `.index/` git dışı) henüz yoksa kanca `nvidia-smi` beklemeden `bellek sistem --tara` sürecini ayrık başlatır (`start_new_session=True`, 600 sn debouncing, silinmiş vault'u yeniden yaratmaz). (3) **Tek seferlik en düşük öncelikli kart satırı (`inject.build_card` / `session_context`):** önbellekte kullanılabilir NVIDIA GPU + canlı `vektor.installed_config()` CPU + `not_gosterildi` kapalı + `prefs.json` `"sistem_kontrol"` açık (varsayılan açık; `bellek prefs --sistem-kontrol off` kapatır) ise oturum kartına `card_budget_chars` içinde en düşük öncelikli tek kısa İngilizce satır girer — kural, tercih, dikkat satırı ve tüm bölüm öğelerinden sonra yer kalırsa eklenir; yer yoksa düşer, `omitted_total` (`where="card:sistem"`) ile sayılır ve gösterildi işaretlenmez. Yalnız gerçek oturum enjeksiyonunda (`session_context`, `mark_system_shown=True`) `.index/sistem.json` içinde `not_gosterildi=true` işaretlenir (`doctor`, `kartbakim` ve `bellek card` önizlemesi notu tüketmez); `bellek sistem --yeniden` yeniden tarar ve notu yeniden kurar. Tur başı bağlam (`UserPromptSubmit`) bu satırı asla almaz. (4) **Rehber ve belge:** `docs/vector-search(.tr).md`'ye S-83 ölçümleri ve tartılacak etkenlerle "Should I use the GPU?" / "GPU kullanmalı mıyım?" bölümü, `INSTALL.md` Adım 4'e tek cümle eklendi. **Reddedilen seçenekler:** kanca içinde eşzamanlı `nvidia-smi` çalıştırmak (oturum açılışını bloklar); kurulumda GPU önermek (S-109); ajanın kullanıcıya sormadan `--gpu` kurması; `build_card` varsayılanında notu tüketmek (`doctor` ilk oturumdan önce notu yakardı). *Öldürücü:* `tests/test_sistem.py` (sahte `nvidia-smi`/`lspci`/`/sys`/`/proc`, ayrık tetik, tek seferlik kart satırı, CUDA/GPU-yok/vektör-kapalı/prefs-kapalı/tur-bağlamı dışlaması, `--yeniden` yeniden kurma, bütçe düşümü + sayaç, `doctor` tüketmeme, `BELLEK_SISTEM=0` test yalıtımı).

**S-112: CLI vektör sorgusu proje adını taşır, tek terim kapısı r_idf 0,60→0,90 (2026-12-03, 0.49.1).** Deney 5 (`bellek-projects/gomme-deneyi/deney5`: PROTOKOL, AYAR-SONUC, ADAY, HAKEM-SONUC) önceden kayıtlı protokolle üç aileyi sınadı: büyük gömme modeli (gemma-fp32, Qwen3, e5-large), yeniden sıralayıcı, ucuz ayarlar. Ayar kümeleri v2–v4, tek koşuluk kör hakem v5 (`tests/holdout5`). Birincil aday (gemma-fp32 + kapsam + r_idf 0,90) v5 kapısından geçemedi: kanca recall@5 0,77=canlı, abstention 0,5→0,3. Proje sahibi kararı (2026-12-03): yalnız ucuz kısımlar, aşırıya kaçmadan, büyük model yok. Karar: (1) CLI'da (explicit) proje kapsamlı sorgu vektöre `"<kapsam>: <sorgu>"` olarak gider (dil bağımsız biçim; `"<kapsam> projesi: <sorgu>"` ile fark alakasızda 445/449). (2) `explicit_term_r_idf` 0,60→0,90. Ölçüm: v2–v4 CLI recall@5 0,900→0,917, abstention 0,667→0,700, alakasız 521→449; v5 recall@5 aynı, alakasız 265→213, MRR 0,622→0,663. **Reddedilen:** kancada kapsamlı sorgu (ayar kümelerinde alakasız 61→123); büyük modeller ve yeniden sıralayıcı (v5'te kazanç yok, 4 GB GPU'ya birlikte sığmıyor, CPU'da p95 220–260 ms). Bilinen sınır: v5'te CLI abstention her türde 0/10 (sözcüksel dahil); bu değişiklik onu çözmez. *Öldürücü:* `tests/test_vektor.py::MergeTest.test_cli_scoped_query_carries_project_name`.

**S-113: karar kapısı (2026-12-03, 0.50.0).** Bulgu: ajan sıkıştırma eşiği için yalnız hesaplanabilen ölçüye (maliyet) bakıp net öneri verdi (%80); kullanıcının asıl amacına (uzun işin başarısı) gelen ölçülmemiş risk kullanıcı tarafından yakalandı. İstek: popüler GitHub skill paketlerinin iyi yanlarını harmanlayıp bellek'in parçası yapmak; skill mi mimari mi kararı ajana bırakıldı. Tarama `bellek-projects/karar-kapisi/ARASTIRMA.md`. Karar: üç katman, çünkü tek başına skill model kararın önemli olduğunu fark etmezse açılmaz, tek başına kanca ise yalnız metinle verilen öneride hiçbir araç olayı görmez. (1) `AGENTS.md` bloğuna tek satır (her vault oturumunda, ~250 karakter; kart bütçesine dokunmaz). (2) Yerleşik `bellek-karar` skill'i: amaç (belirsizse tek soru, mattpocock grilling) → ölçülen/varsayılan (superpowers verification) → ön ölüm ve tersine çevirme (devils-advocate) → fark etme ve geri alma → yalnız riskli kararda taze bağlamlı çürütme (addyosmani doubt-driven) → ölçülmemiş riskle başlayan yanıt; orantılılık: küçük, kolay geri alınan adım atlanır. (3) `bellek karar sina`: amaç, öneri ve kanıt (ajanın gerekçesi ASLA; inceleyici çerçeveyi miras almasın) salt okunur, taze bağlamlı bir ajana gider (`devir.run`, `oku`; yeni `allow_self` yalnız `oku`da, derinlik sınırı aynen), tek tur, son satır `VERDICT: HOLDS|WEAK|BROKEN`; kullanıcı metni veri bloklarında, kapanış etiketleri etkisizleştirilir; sonuç episode olarak yazılır. Varsayılan çürütücü çağıran CLI'nin yeni oturumu (aynı giriş, aynı kalite); `prefs.json` `karar_hakem`. (4) Ayar dosyası kapısı (PostToolUse, deterministik, dil bağımsız): vault dışı `~/.<klasör>/…`, `~/.<dosya>` ya da `/etc/…` düzenlenince dosya başına bir kez not, oturumda en çok 5; proje deposu dosyaları ve veri klasörleri (`.cache`, `.local` …) dışarıda; fail-open, `decision_gate_on` sayacı; `karar_kapisi: false` / `BELLEK_KARAR=0`. **Reddedilen:** büyük paket kurmak (SkillsBench: odaklı ≤3 modüllü skill daha iyi, bağlam maliyeti); çok sesli konsey ya da çok turlu tartışma (ICLR 2025 MAD değerlendirmesi tek ajanı tutarlı geçemedi; maliyet); kullanıcı mesajında anahtar sözcükle tetik (dile bağlı, @sqii); Stop kancasında yanıt metnini tarama (dile bağlı, yanlış alarm); karta satır eklemek (S-65 kanca tavanı). **Ölçülmemiş:** skill'in davranış etkisi. SkillsBench'e göre modelin kendi yazdığı skill ortalamada fayda sağlamıyor; bu skill de ajan yazımı olduğundan etkisi senaryo sınavıyla ölçülür (`bellek-projects/karar-kapisi`), fark çıkmazsa skill gövdesi değiştirilir ya da kaldırılır. Bilinen sınır: kabukla yapılan düzenleme (`sed -i`) görülmez; vault dışı oturum AGENTS satırını görmez. *Öldürücü:* `tests/test_karar.py` (23 test: istem gerekçe taşımaz ve etiket kaçışı, hüküm ayrıştırma, varsayılan hedef, ayar dosyası sınıflaması, kancada dosya başına bir kez/tavan/kapatma/agy/fail-open, sahte CLI ile uçtan uca salt okunur koşu, kayıt, prefs hakemi, hükümsüz çıkış 1, zincir koruması). Canlı ilk koşuda bulunan hata: OpenCode V2'de `opencode run` ortak arka plan servisine bağlandığı için `OPENCODE_CONFIG_CONTENT` ile tanımlanan `bellek-oku` ajanı bulunamıyordu (`Agent not found`; `bellek devret --to opencode --mode oku` da aynı hatayı taşıyordu). `oku` komutu artık `--standalone` ile özel sunucu açar; canlı sınamada ajanda Bash aracı yoktu ve `touch` denemesi dosya üretmedi. Bilinen sınır: `--standalone` bayrağı olmayan eski OpenCode sürümlerinde `oku` koşusu hata verir (sessiz değil).

**S-114: yeni sürüm bildirimi ısrarlı ve 6 saatte bir (2026-12-03, 0.51.0).** Bulgu: başka bir kullanıcıda yeni sürüm çıktığı hâlde ajan söylemedi, kullanıcı sordu. Ölçüm (proje sahibinin makinesi): son kontrol 01:02'de 0.47.0'ı gördü; aynı gün 0.48.0, 0.49.0, 0.50.0 çıktı ve 24 saat dolmadığı için hiçbiri bilinmiyordu. Ayrıca S-71 satırı ("Tell the user briefly, once … Do NOT update anything yourself") kartın sonunda bilgi gibi duruyor, ajan söylemeyebiliyordu. Kullanıcı kararı: aralık 6 saat; ajan kullanıcının isteğini yerine getirmeden önce güncellemeyi önersin, ısrar etsin, ardından güncelleyip sağlık denetimini yapsın ve isteğe dönsün. Karar: (1) `guncelleme_aralik_saat` 24 → 6 (hata sonrası aralık 6 kalır). (2) Satır buyruk oldu: `BEFORE the user's request: urge them to update first and insist; when they agree run ./bellek guncelleme uygula (pull+update+doctor), then resume the request.` En uzun sürüm sayılarıyla 217 karakter; 220'lik ayrılmış pay ve 9720 kanca tavanı değişmedi. (3) Yeni `bellek guncelleme uygula`: gömülü motorun kaynağında (`.bellek/motor/SOURCE`) `git pull --ff-only` → vault başlatıcısıyla `update` (duman testi düşerse kendisi geri alır) → yeni motorla `doctor`; ilk başarısız adımda durur, `reset`/silme yok, çıkış 1. Onay şartı kalır: S-71'in tedarik zinciri gerekçesi (uzak kodu kendiliğinden çalıştırmamak) korunur, kurulum kullanıcının "evet"ine bağlıdır; değişen yalnız ajanın sessiz kalmamasıdır. Uzak metin hâlâ bağlama girmez (satır doğrulanmış sayılardan kurulur). Açık kalan (bu sürümde çözülmedi): bildirim yalnız oturum başında okunur ve kontrol aynı anda ayrık başladığı için en erken bir sonraki oturumda görünür; satır nereye girdiyse (başka klasördeki oturum, zamanlanmış iş) orada "bildirildi" sayılıp 7 gün susar. *Öldürücü:* `tests/test_guncelleme.py` (`Uygula`: sıra, pull düşünce update yok, update düşünce doctor yok, kaynak yoksa hiç komut yok, CLI çıkış kodu; `Bildirim`: buyruk metni ve onay şartı; `Kontrol`: 6 saat).

**S-115: halka açık depo gizlilik temizliği ve yayın kapısı (2026-12-03, 0.52.0).** Bulgu (proje sahibinin sorusu "vault ile halka açık bellek karışmaz değil mi" üzerine denetim): yapısal ayrım sağlamdı (vault gizli ayrı depoda, her gönderimde gizlilik doğrulaması, halka açık yayın yalnız motor etiketinin anlık görüntüsü), ama halka açık ağaçta kişisel izler vardı: sahibin hitap ve renk tercihi örnek olarak, özel bir model sağlayıcısının adı, karar modeli ve sağlayıcıya özgü uç noktası, yerel klasör ve eski vault adları, iki oturum kimliği. Yayın öncesi tarama elle yapılıyordu; vault gizlilik doğrulaması 24 saat önbellekteydi. Proje sahibi kararı: tüm temizlik yapılsın, eski sürümler halka açık depodan kaldırılsın, son temiz sürüm kalsın. Karar: (1) Metin, yorum ve test verisi temizlendi (örnekler nötr sözcüklerle değişti; anlam ayrımı gereken testlerde iki ayrı sözcük korundu). (2) HTTP arka ucunda aşama 1 artık sağlayıcıya özgü uç noktayı çağırmaz; CLI arka ucuyla aynı istem standart `/chat/completions` ile gider (güven = seçilen etiketin olasılığı; `llm_decision_model` varsayılanı sohbet modeli). Bedel: aşama 1'in olasılık dağılımı artık modelin beyan ettiği güvendir, sınıflandırıcı olasılığı değil (CLI arka ucunda zaten böyleydi, S-108). (3) `scripts/yayin_gizlilik.py`: bir etiketin ağacını (çalışma dizinini değil) tarar; yerleşik kurallar gerçek ev dizini yolu ve e-posta; kişisel terimler depoya girmeyen `~/.config/bellek/yayin-yasak.txt` listesinden (liste de kişisel bilgidir); liste yoksa çıkış 2, bulgu varsa 1 ve yayın yapılmaz. (4) `senkron_gizlilik_cache_saat` 24 → 1. (5) Halka açık depoda geçmiş tek commit'lik temiz anlık görüntüyle değiştirildi, eski etiketler silindi. **Bilinen sınırlar:** önceden klonlanmış kopyalarda eski geçmiş kalır; GitHub'da başvurusuz kalan commit'ler SHA ile bir süre erişilebilir olabilir (kesin silme GitHub Destek ister); var olan klonlar `pull --ff-only` ile ilerleyemez, bir kez yeniden eşitleme gerekir. *Öldürücü:* `tests/test_yayin_gizlilik.py` (7 test: temiz ağaç, ev yolu/e-posta/yasak terim, dosya adı, etiket-çalışma dizini ayrımı, liste yokken çıkış 2, ikili dosya, listenin depoda olmaması), `tests/test_llm_night.py` (aşama 1 de `/chat/completions`), `tests/test_otosenkron.py` (1 saatlik önbellek).

**S-116: ek paketler ve tur başı keşif ipucu (`bellek extra`) (2026-12-04, 0.53.0).** Bulgu: motorun dışında yaşayan isteğe bağlı özellikler (ör. OpenChamber uzantıları) kullanıcıya hiç görünmüyordu; motorun kaynağına paket adı/katalog içeriği koymak ise motoru tek bir kataloğa bağlar ve her yeni pakette sürüm çıkarırdı. Karar: (1) **Ayrı katalog deposu**: varsayılan `https://github.com/turkerinal/bellek-extra.git`, `BELLEK_EXTRA_KAYNAK` ile git URL'si ya da yerel klasör. `bellek extra guncelle` klonu `<vault>/.bellek/extra/depo` altında tutar (`--depth 1`; yerel klasör `file://` ile), katalogu doğrulayıp `guncellendi` alanıyla `<vault>/.bellek/extra/katalog.json` notuna yazar. Doğrulama: `surum == 1`, ad `^[a-z0-9][a-z0-9-]*$`, `yol` göreli ve `..`/mutlak değil, `ozet.tr/en` dolu, `anahtarlar` dize listesi; geçersiz giriş uyarıyla atlanır. (2) **Komutlar**: `liste` (not yoksa önce `guncelle`; dil `LANG` ile tr/en), `ara` (Türkçe katlamalı, sözcük başı), `goster`, `kur` (`--hedef` ya da projeler klasörü/<ad>; var olan hedef `--guncelle` olmadan reddedilir, `--guncelle` yalnız paketten gelen dosyaların üzerine yazar, `.git` kopyalanmaz, paketten hiçbir şey çalıştırılmaz; ajanın sonraki adımı Türkçe yazılır). (3) **Keşif**: `inject.prompt_context` tur başında yalnız yerel katalog notunu okur (ağ YOK, her hata fail-open); `anahtarlar` ifadeleri `textnorm.fold_tr` ile katlanmış istemde sözcük başında eşleşirse tek İngilizce blok eklenir. Paket oturumda en çok bir kez gösterilir (`gosterilen.json`, son 200 oturum). Kayıt isabeti yoksa ipucu normal başlık olmadan tek başına döner; salt onay mesajlarında hiç eklenmez; kart ve recall indeksine girmez. (4) **Gizlilik/sınırlar**: klon ve notlar `.bellek/extra/` altında, vault git'inden dışlanır (`.gitignore` + `vcs.IGNORES`); ağ yalnız açık `extra` komutlarında, 60 sn zaman aşımı ve `GIT_TERMINAL_PROMPT=0`; hata kısa Türkçe mesaj, traceback yok. Üçüncü taraf katalog güvenilmez metindir: `kur` yalnız kopyalar, kurulum adımlarını kullanıcı onayıyla ajan uygular. **Reddedilen:** paket adlarını/katalogu motor kaynağına gömmek (motor tek kataloğa bağlanır, her paket motorda sürüm ister); keşifte ağa çıkmak (tur gecikmesi ve gizlilik); ipucunu oturum kartına koymak (S-65 bütçe tavanı ve kart kalıcılığı); `kur`un paket kurulum betiğini çalıştırması (tedarik zinciri; S-71/S-114 onay ilkesi). Bilinen sınır: yalnız `anahtarlar` eşleşmesi tetikler (ad/özet eşleşmesi ipucu vermez); katalog notu bayatsa keşif eski paketleri gösterir, tazelemek açık `guncelle` ister. *Öldürücü:* `tests/test_extra.py` (9 test: yerel git kaynağıyla güncelleme/not, yol kaçışı ve geçersiz adın atlanması, liste/ara/goster, `kur` kopyalama/reddetme/`--guncelle` ve kullanıcı dosyasının korunması, ipucunun oturumda bir kez/ilgisiz istemde yok/katalog yokken yok/kayıt isabetiyle birlikte ve tek başına çalışması, salt onayın sessizliği, 200 oturum sınırı).

**S-117: tam motor hata avı ve düzeltmeleri (2026-12-04, 0.54.0).** Bulgu: kullanıcının zamanlanmış iş nöbetçisinde (motor dışı) sahte testlerle geçen ama gerçekte hiç çalışmayan bir kurtarma yolu bulundu; proje sahibi motorda da gözden kaçan sorun olabileceğini söyleyip tüm motorun taranmasını istedi. Yöntem: iki bağımsız ajan motoru iki yarıya bölüp satır satır, salt okunur taradı; her bulgu geçici dizinde yeniden üretildi (PROVEN) ya da şüpheli (SUSPECTED) işaretlendi; baş ajan kritik bulguları ayrıca yeniden üretti. 17 PROVEN bulgu düzeltildi, her biri önce kırmızı testle. Önemlileri: (1) kabuk kapısı değişkene atanmış komut adını çözmüyordu (`R=rm; $R -rf <vault>/notes` geçiyordu) — komut sözcüğü bilinen atamalarla genişletilir, çözülemeyen komut sözcüğünde yol argümanları yazma hedefi sayılır; (2) vault kökü ve ataları korumasızdı (`rm -rf <vault>`, `find <vault> -delete`, `mv <vault>`) — `.` korunan desenlere eklendi, köke/ataya yıkıcı işlem reddedilir, ataya yeni dosya yazmak ve kardeş projeler serbest kalır; (3) yetki onay katmanı atama/alias/komut ikamesiyle gizlenen yükseltme sözcüğünü kaçırıyordu; (4) eksik `rules` ekseni sessizce her şeyi reddediyordu ve doctor TAMAM diyordu; (5) doctor'ın fail-open yakalayıcısı tanımsız sayaç adıyla doctor'ı düşürüyordu (tüm `audit.count` adlarını denetleyen statik test eklendi). Ayrıca: `init --vault`, atomik/kilitli `prefs.json`, gece anahtarı ve systemd hata yolları, SQLite URI kaçışı, benzersiz geçici adlar, symlink `opencode.json`, config tip hatası, `card --breakdown` kuyruğu, `extra` projeler klasörü. Aşırı engelleme sınaması: 16 gündelik zararsız komut (proje içi `rm -rf build`, `find . -delete`, `$PYTHON x.py`, `"$@"`, ataya `cp`/`touch`) geçer, 8 yıkıcı biçim reddedilir. **Açık kalan:** eşzamanlı iki oturumda `quote_in_prompts` en son güncellenen oturumu seçer (SUSPECTED, deterministik yeniden üretim yok). *Öldürücü:* `tests/test_shellgate.py`, `tests/test_guard.py`, `tests/test_yetki.py`, `tests/test_gate_static.py`, `tests/test_cli.py`, `tests/test_gece.py`, `tests/test_secret_commit.py`, `tests/test_skillscan.py`, `tests/test_kullanim.py`, `tests/test_extra.py`, `tests/test_kisaid.py`, `tests/test_denetim_s74_a.py`.

**S-118: tek kod tabanıyla Linux, Windows ve macOS (2026-12-04, 0.55.0).** Bulgu: motor yalnız Linux'ta koşulmuştu; Windows 11 VM'de tam takım koşunca kodlama, yol, kilit, süreç ağacı, `.cmd` argüman ve başlatıcı hataları çıktı. Karar: ayrı dal/çatal yok; platform farkı küçük yardımcılarda (`_io`, `_proc`, modül düzeyi `_NT`/`_PLATFORM` bayrakları testte yamalanabilir), Linux davranışı bayt bayt aynı kalır; her düzeltme önce kırmızı test. Gece zamanlayıcısı Windows'ta Görev Zamanlayıcısı (InteractiveToken: S4U/parolalı görev standart kullanıcıda toplu iş oturum hakkı ister), macOS'ta launchd LaunchAgent; Windows'ta gerçek görevle uçtan uca sınandı, yükseltilmiş kabukta kurulum ACL yüzünden görevi bozduğu için uyarı verir. macOS gerçek makinede sınanmadı. CI eklenmedi (proje sahibinin kararı: maliyet); Windows takımı yerel VM'de koşulur.

**S-119: senkron sessizce duramaz (2026-12-05, 0.58.0).** Bulgu: 0.55.1 güncellemesinin commit'lemediği başlatıcı, `senkron.run`'ın "commit dışı dosya varsa hiç başlama" kuralına takıldı; otomatik senkron ~14 saat (63 deneme) düştü, kart hiçbir şey göstermedi, doctor yalnız UYARI verdi ve süreyi yanlış ("3 gündür") yazdı; ajana önerilen `git checkout` kabuk kapısında engelliydi. Proje sahibi: "senkron her zaman düzgün çalışmalı, bir daha olmasın". Karar: (1) motorun standart başlatıcı içerikleri kurcalama değildir (zararsız, çalıştırılabilir olmalı); (2) commit dışı dosya hazırlık alanında değilse ve gelen değişikliğe değmiyorsa senkron commit'lenmiş geçmişi yine taşır, dosya raporlanır; (3) art arda 3 hata + 6 saat başarısızlık doctor HATA ve kart dikkat satırıdır; (4) son başarı ayrı saklanır; (5) ajan `commit --geri-al` ile kendi kurcalamasını geri alabilir (yalnız HEAD'e dönüş, günlük hariç). Onay (`--onayla`) yine yalnız insanda.

**S-120: gece LLM'i mutlaka çalışır ve doctor uyarılarını düzeltir (2026-12-05, 0.59.0).** Proje sahibi: "doktorun uyarıları gece llm de o an hangi hesap model hangisinde erişim varsa onunla düzeltsin … bir liste olsun hangi sağlayıcının hangi modeli önce denecek … gece llm i mutlaka çalışsın". Kararlar: (1) **Yedek zinciri** (`BELLEK_LLM_ZINCIR`, `gece kur --zincir`): sıralı `cli:model` halkaları; düşen halka (çıkış kodu, hata olayı, zaman aşımı, boş/ayrıştırılamayan yanıt) sıradakine geçer; çalışan halka gece boyunca yapışkan (düşen hesap her çağrıda yeniden denenip kota/süre yakmaz); her deneme çağrı tavanından düşer; hepsi düşerse her halkanın nedeniyle hata (Attention satırı aynen). Kurulumda her halka bir deneme çağrısıyla sınanır, en az biri çalışmalı. (2) **Doktor bakımı** (`doktorbakim.py`): yalnız deterministik denetimle sınırlanabilen uyarılar — bayat kaynak (alıntı dosyada birebir + doğrulama çağrısı → aynı metinle yeniden yazım; ya da listelenen daha yeni kayda arşiv + doğrulama) ve pinned `Durum (…)` paragrafı (bugünün tarihi, sürüm/test sayısı yasak, tavan, doğrulama, karşılaştır-yaz). Bu, S-72'nin "kod pinned'e yazmaz" kuralını yalnız Durum paragrafı için gevşetir. Kullanıcı beyanına dokunulmaz. Süpersede zinciri, fail-open sayacı ve commit edilmemiş dosya gibi uyarılar model işi değildir; `gece durum`da "elle kalan" olarak listelenir. Düzeltilecek uyarı yoksa model çağrılmaz. **Reddedilen:** her halkayı her çağrıda baştan denemek (düşen hesap her çağrıda zaman aşımı yer); pinned dosyanın tamamını modele yazdırmak (eğri bilgi birikir); alıntısız/doğrulamasız yeniden çapalama. *Öldürücü:* `tests/test_doktorbakim.py`, `tests/test_llm_night.py` (`test_chain_*`, `test_night_cli_runs_doktor_bakimi_through_chain_and_records_it`), `tests/test_gece.py` (`test_chain_install_*`).

**S-121: yeni sürüm bildirimi kaybolmaz ve öne çıkar (2026-12-05, 0.60.0).** Bulgu (proje sahibi): "imaların sohbetinde güncelleme olduğu bilgisi her zaman gelmiyor yada önemsiz bir şey gibi sonlarda yazıyor". Nedenler: (1) satır kanca tavanına dayalı kartın EN SONUNA ekleniyordu (kesilebilir, ajan önemsiz sayıyor); (2) ilk gören oturum (gece işi, devir, alt ajan) bildirimi herkes için 7 gün susturuyordu. Karar: bildirim kartta değil, her sohbetin ilk tur bağlamının EN BAŞINDA; kısıtlama küresel değil oturum başına (oturum durumunda `guncelleme_gosterilen`); metin "IMPORTANT" ile başlar ve yanıtın ilk satırı olmasını, kullanıcının dilinde, sona not olmamasını ister; devredilen oturum (`BELLEK_DEVIR_DERINLIK`) almaz; kart payı (`guncelleme_bildirim_max_chars`) doctor ve testlerden kalktı, `guncelleme_hatirlat_gun` silindi. Onay şartı (S-114) aynen kalır. *Öldürücü:* `tests/test_guncelleme.py` (`test_no_global_silence_each_session_gets_it_once`, `test_first_prompt_of_each_session_leads_with_notice`, `test_notice_not_buried_at_end_of_card`, `test_delegated_session_does_not_consume_notice`).

**S-122: ilk kurulumdan itibaren olabildiğince otomatik (2026-12-05, 0.61.0).** Proje sahibi: "bu bellek projemizi kullanıcak insanlar bile ilk başladıklarında olabildiğince herşey otomatik olsun benim otomatik tercihlerim ve varsayılanlarımı önceliklendirerek güncelle"; ayrıca kanıtla çelişen eski kaydı düzeltmek için onay istenmesine itiraz etti. Tarama: git, vektör, gece LLM, senkron, commit zaten varsayılan açık; kurulum Enter ile biter. Kararlar: (1) iki girişli CLI varsa bayraksız gece kurulumu `opencode, claude` yedek zincirini kurar (S-120 tercihinin herkese varsayılanı); kurulumda düşen CLI eklenmez, açık `--cli/--model` tek CLI kalır. (2) AGENTS bloğu: ölçülmüş kanıtla çelişen kayıt sormadan `--supersedes` ile düzeltilir ve bildirilir; yetki artıran ya da kullanıcı tercihini gevşeten düzeltmede sorulur. **Sahibinin yanıtı (0.62.0):** küresel köprü varsayılan açık (sorusuz kurulumda da; `--no-global`/`BELLEK_GLOBAL=0` kapatır, testler HOME yalıtmadıkça kapalı koşar); yeni sürüm onaylı kalır (tedarik zinciri). *Öldürücü:* `tests/test_gece.py` (`test_autodetect_prefers_opencode_over_claude_and_never_prints_secrets`, `test_autodetect_probes_opencode_model_and_falls_back_to_claude`), `tests/test_layout.py` (`OtomatikDuzeltme`).

**S-123: OpenChamber/OpenCode ayarları kendiliğinden kurulur (2026-12-05, 0.63.0).** Proje sahibi: "Elle girmeye gerek kalmadan herşey varsayılan olarak otomatik tanımlandıkça kurulsun yani openchamber kullanıldığı fark edilir ise otomatik kursun". Bulgular: (1) bağlam ayarları (S-62) yalnız öneriliyordu, `setup` yalnız üç araç anahtarını yazıyordu, `update` hiç bakmıyordu; (2) OpenChamber arayüz parolası varken yerel uç 401 döner, API yolu bu kullanıcılarda hiç çalışmıyordu; (3) opencode 2.4.3'te sıkıştırma Claude Agent'a da uygulanıyor (14 günde 47 olay, ~249K) — S-62/2 ve S-103'teki "uygulanmaz" artık geçersiz. Kararlar: `openchamber.oto_kur` önerilenlerin hepsini yazar (araçlar, `warming.mode=session`, `warming.minutes=60`, `compaction.auto`, büyük pencere varsa `buffer=75%`, pencerelerden hesaplanan `keep.tokens` ≤30K, `background=false`); sıkıştırma anahtarları her zaman dosyaya (OpenChamber onları bellekte tutmaz), uygulamanın bellekte tuttukları açıkken uçtan, kapalıyken dosyaya; uç 401/hata verirse ayar bekler (dosyaya yazılmaz, uygulama üstüne yazardı). Sahiplik: bellek yazdığını `~/.config/bellek/openchamber.json`'da tutar, sonradan farklılaşan değer kullanıcınındır ve dokunulmaz; `--uygula` zorlar. Tetikler: setup, update (yeni motorla alt süreç), SessionStart kancası (ayrık; yeni ayar sürümü, bekleyen 20 dk ya da 6 saat). Model yönlendirme OpenChamber'da varsayılan kapalı olduğu için yazılmaz. Parolayı aşmak (jwt-secret ile oturum imzalamak) bilinçli olarak yapılmadı. *Öldürücü:* `tests/test_opencode_doctor.py` (`OtoKurulum`, `test_setup_openchamber_running_locked_waits_and_file_untouched`), `tests/test_kurulum_uctan_uca.py` (`test_setup_gece_with_fake_opencode_and_claude_e2e`).

**S-124: öneri onayı için etkileşimsiz insan kanalı (2026-12-06, 0.65.0).** Proje sahibi önerileri Telegram
düğmesiyle onaylamak/reddetmek istedi. `proposals approve|reject` yalnız TTY'de insan için açıktı (ajan kendi
önerisini onaylayamasın). Ek kanal: `--kanal telegram --kimlik <sayısal kullanıcı kimliği>`; kabul koşulu ajan ortam
değişkenlerinin (`CLAUDECODE`, `CODEX_SANDBOX`, `OPENCODE`, `BELLEK_AGENT`) hiçbirinin olmaması ve süreç ata
zincirinde (Linux `/proc`) ajan CLI'si (opencode, claude, codex, agy, gemini…) bulunmaması. Karar kaydı
`authored_by=user`, kaynak `telegram:<kimlik>:proposal:<id>`; sayaç `proposal_decided`. İkinci katman: kabuk kapısı
ajan kabuğundaki her `proposals … approve|reject` ve `--kanal telegram` çağrısını (tırnak/ters bölü/satır devamı
temizlenerek) RET eder (`shellgate.proposal_decision`). Sınır (best-effort, aynı kullanıcı): değişkenle kurulan
sözcük ya da ajanın yazdığı betik kabuk kapısından geçer ama ata denetimine takılır; çift çatallanıp systemd'ye
bağlanan süreç (`systemd-run --user`, `setsid -f`, cron) ata denetimini de atlatır; güvence denetim izi (kaynak ref +
sayaç + git commit) ve kanalın yalnız sahibin düğmesini ileten bota bağlı olmasıdır. Öldürücü test:
`test_oneri_kanali`.

**S-125: gece bakımı uyarıları kalıcı olarak önler; private vault'ta kişisel bilgi taraması yok (2026-12-10, 0.73.0).**
Proje sahibi: "1 ve 2 yi düzelttir ama bir daha 1 ve 2 de sorun çıkmayacak şekilde önlemler al … eğer gece llm
yetmiyor ise günde 2 defaya çıkaralım"; "sadece halka açık olanlar gizlilik kontrolünden geçmeli". Ölçüm
(2026-12-06..10, canlı vault): ortak 20 çağrılık gece bütçesi her gece doldu (`capped`); önce çalışan kart bakımı
9-12 çağrı harcadı, doktor bakımı 0-9 bayat kayıt sorabildi; "tut" önbelleği `hash|durum|boyut:mtime` anahtarlıydı
(her gün değişen CHANGELOG'daki kayıt 5 gece üst üste soruldu, dosyası silinen kayıt hiç sorulmadı); belgeler
İngilizceye çevrilince Türkçe alıntılar kardeş dosyada kaldı; kart bakımının 63 "sığmayan"ının 56'sı kartın S-98
gereği BİLEREK gizlediği konulu kayıttı, doctor'un uyardığı tek kayda sıra hiç gelmiyordu; zincirin ilk halkası
uzun istemlerde her gece 240 sn zaman aşımı yiyordu. Kararlar: (1) doktora ayrılmış çağrı payı (8); bayat oran uyarı
eşiğinin %75'ine ulaşınca doktor önce, 2 kat eylem tavanı ve koşu başına bir kez +20 çağrı; (2) "tut" süreli: 7 gün
sonra koşulsuz, dosya ya da yeni kayıt kümesi değiştiyse 3 gün sonra; hiç sorulmamış önce; (3) modelsiz taşıma: eski
alıntı aynı git deposunda başka izlenen dosyada HARFİ HARFİNE geçiyorsa oraya çapalanır (`git grep -F`; vault'un
kendi deposu aranmaz; kullanıcı beyanı yazılmaz); (4) uzun blok parçalanır, çeviri kardeşi de sunulur; (5) kart
bakımı konulu kaydı aday saymaz, doctor'un uyardığı bölüm önce, %10 pay (taşmadan önce); konusuz AJAN kaydına tek
araç/proje adı geçiyorsa doğrulamayla konu atanır; (6) art arda 2 koşu düşen halka 3 gün zincir sonunda (geçici;
sıra ayarı değişmez); (7) gün içi bakım turu `night --llm --bakim` (12 saat sonra; yinelenme denetimi yok: gecede
2-5 aday ölçüldü, ikinci tur kota yakardı), `OnFailure=hata-bildir@`; `gece durum` kalan uyarının ölçüm anını
gösterir. (8) Gizlilik: kişisel bilgi (ev yolu, e-posta) taraması yalnız private olduğu son doğrulamadan (çevrimdışı,
≤ `senkron_gizlilik_azami_gun`) bilinen ve TÜM uzak adresleri o depoya çıkan vault'ta atlanır; sır ve tehlikeli ad
taraması her durumda; uzak yok/eşleşmeyen/public/bayat → tam tarama (fail-closed). `--path` depoları, push kapısı,
`scripts/yayin_gizlilik.py` değişmedi. **Reddedilen:** kart bütçesini kendiliğinden büyütmek (kullanıcı tercihi,
kanca tavanı); kullanıcı beyanına konu atamak ya da taşımak (beyan değişmez); alıntıyı benzerlikle (birebir
olmadan) yeniden çapalamak; bayat oran eşiğini gevşetmek; zincir sırasını kalıcı değiştirmek. **Açık:** model
taşan kullanıcı kuralı için "tut" derse kart uyarısı kalır (7 gün sonra yeniden sorulur); çözüm kullanıcıda (kartı
büyütmek ya da kuralı birleştirmek). *Öldürücü:* `tests/test_bakim_s125.py` (Butce, Baski, Onbellek, Tasima,
Excerpt, KartPay, KonuAtama, Zincir), `tests/test_gece.py` (`BakimTuru`), `tests/test_gizlilik_private.py`,
`tests/test_kartbakim.py`.

**S-126: tercih/kural kartta tarihçeden önce; LLM bütçesi 5 kat, süre sınırı ve tur kilidi; zincirde efor varyantı
(2026-12-11, 0.74.0).** Proje sahibi: "gece ve gündüz llm bütçelerini 5 kat arttır"; kart taşmasında "Birleştir";
"Beklemeyi 120 saniye yap"; "Hepsinin efor ismi ayrı olabilir kontrol et en yüksek eforu seç". Ölçüm (canlı vault):
iki dil kuralı birleştirildikten sonra da `bellek` proje kartı "Kurallar ve dersler +2" diyordu; tercih+kural
toplamı bütçeye sığıyordu ama 1. turdaki açık iş/karar/oturum payları kuralları dışarıda bırakıyordu; kart bütçesi
büyütülemez (kanca tavanı 9720, Claude Code 10.000 kırpması). Kararlar: (1) tercih ve kurallar ("apply these")
payları dolunca kalan bütçenin tamamını tarihçe/bilgi bölümlerinden ÖNCE alabilir (öteki bölümlerin "+N" satırına
yer ayrılır); kırpmada önce tarihçe/bilgi bölümleri küçülür, gerekirse sıfıra; toplam bütçe ve S-65 tavanı aynen.
(2) Tercih+kural tek başına bütçeyi aşarsa doctor bunu ayrı ve açık söyler, kart bakımı alt konuya bölmeyi ÖNERİR
(uygulamaz; kullanıcı beyanı değişmez). (3) Bütçeler 5 kat (100 çağrı; doktor payı 40; baskı eki 100; kart 25,
doktor 50 eylem); zaman aşımı 120 sn. (4) Tur `gece_azami_sure_saat` (10) saatten sonra yeni çağrı yapmaz; systemd
`TimeoutStartSec` = sınır + 1 saat; ikisi de 03:30 ile 15:30 arasındaki 12 saate sığar. (5) `night --llm`
`.locks/gece-llm.lock` alır; doluysa tur atlanır (hata değil, `gece durum`da görünür). (6) Zincir halkası
`hesap/model#varyant`; kurulum varyantı OpenCode kataloğuyla denetler, geçersizde hata verir, verilmemişse en yüksek
eforu seçer. **Reddedilen:** kart bütçesini büyütmek (kanca tavanı); kullanıcı kaydını kendiliğinden bölmek ya da
konu atamak; varyantı sessizce yok saymak; turu systemd ile öldürmeye güvenmek (yarım yazım riski; zarif bitiş
kodda). *Öldürücü:* `tests/test_s126.py` (Butce, Sure, Kilit, KartOncelik, Oneri, Varyant).

**S-127: hafif kişisel katman; kişisel ve private kayıt gece LLM'ine gitmez (2026-12-12, 0.77.0).** Proje
sahibi kapsam için "Hafif katman"ı seçti, ardından "Kişisel katmana başla" dedi. Kararlar: (1) yeni kayıt türü ya da
alan yok; kişi `entity=kisi-<ad>`, yıllık tarih `yillik:AA-GG` (+ isteğe bağlı `hatirlat:N`) etiketi, rutin
`entity=rutin` olan `fact` kaydıdır; anahtarlı yazımda en yeni kazanır (S-45). (2) Etiketler indekse girer
(`notes_meta.tags`, indeks sürümü 12). (3) Kartta "Kullanıcı hakkında" bölümü (pay 0,04, sabit notlardan; 0,22×8.400
yine PIN_SHARE_MAX üstünde): `card_dates_window_days` (14) içindeki en çok `card_dates_max` (3) tarih, en yakını önce,
ve tek satırlık kişi dizini; yalnız kullanıcı kaynaklı (G-01) kayıtlar, private hiç. (4) Ad mesajda tam sözcük
olarak geçince (en az 3 harf) o kişinin kayıtları tur başında gelir. (5) Gizlilik: gece LLM turları (yinelenme
adayları, doktor bakımının bayat kaynak ve kıyas kayıtları) kişisel ve `private` kayıt metnini sağlayıcıya
göndermez; tarayıcı `tam` düzeyde sağlama toplamıyla T.C. kimlik, IBAN (mod 97) ve kart (Luhn) numarası yakalar,
`kesin` düzey (kaynak kod) değişmez; kişi dizini satırı başkalarının sağlık, adres, para ve özel hayat bilgisinin
yazılmamasını söyler. **Reddedilen:** ayrı `person` türü ve doğum tarihi alanı (şema göçü, kazancı az); kişi
kayıtlarını karta tam basmak (bütçe); yaş hesaplamak (yıl tutulmaz). *Öldürücü:* `tests/test_kisisel.py` (Etiket,
KartBolumu, TurBasi, Indeks, TestVerisi, Doktor, Tarayici, GeceDislamasi).

**S-128: çok cihazlı bellek: cihaz kimliği, tek yönetici, cihaz dalları (2026-12-12, 0.78.0).** Proje sahibi
tasarım taslağında cihaz dallarını (B) seçti ve beş öneriyi onayladı. Kararlar: (1) her cihaz rastgele kalıcı bir
kimlik (`c-` + 8 onaltılık) ve ad taşır; kimlik `~/.config/bellek/cihaz.json`dadır, kasaya girmez; kasada yalnız o
cihazın yazdığı `cihazlar/<id>.json` kaydı durur; makine adı yazılmaz, eski damga özeti eşleme için saklanır.
`BELLEK_CIHAZ` etiketi misafir cihazdır (yönetici olamaz, özel kayıt varsayılan kapalı). (2) Tek yönetici,
`policy.json` `cihazlar.yonetici`; ajan kendini yönetici yapamaz: `yonetici-ol`, `mod`, `cikar` ve `ozel ac`
etkileşimli terminal ve onay penceresi ister. Yönetici yokken devri kullanıcı elle yapar, doctor 2 gün sonra uyarır.
(3) Varsayılan `cihazlar.mod=tek-dal` ve yönetici seçilmemiş: her cihaz bugünkü gibi her işi yapar; şema değişmez.
(4) Dallı modda uydu yalnız `cihaz/<id>` dalına gönderir, ana dalı ve öbür cihaz dallarını birleştirir; yönetici
dalları bugünkü denetimden geçirip ana dala birleştirir; yöneticiye ait yollar cihaz dalından alınmaz. Uydu ana dalı alınca alınmayan kendi değişikliği ana dalın sürümüne döner; o yol ana dalda uydunun en son aldığı hâlden beri değişmediyse bu bulgu sayılmaz, bildirilir ve gönderim durmaz (yeni içerik gelmedi); yönetici yolu gerçekten değiştirdiyse bulgu aynen kalır, politika yine insan onayı ister (2026-12-13). Uydu, yöneticinin almadığı yolu ana dalı almadan bir kez daha değiştirirse ve yönetici o yolu değiştirmediyse çakışma uydunun sürümüyle çözülür ve bildirilir; yönetici yine almaz; yönetici değiştirdiyse birleştirme iptal edilir (2026-12-13). (5) Gece LLM'i,
bakım, yinelenme taraması ve motor güncellemesi yönetici seçilince yalnız yöneticide çalışır. (6) `cihaz:<ad>`
etiketiyle cihaza iş; özel kayıt kapalı cihazda private ve kişisel kayıt aramaya, karta ve bağlama girmez; bu bir
gösterme kuralıdır, güvenlik sınırı değildir (tek depoda dal düzeyinde gizlilik yok). **Reddedilen:** kendiliğinden
yönetici seçimi (git'te ortak karar yok, iki yönetici riski); yalnız gelen kutusu akışı (yönetici yokken bellek
donar); `cihazlar/**`u varsayılan korumaya eklemek (her eski kasada doctor hatası; güvenlik kararları zaten korumalı
`policy.json`da). *Öldürücü:* `tests/test_cihaz.py`, `tests/test_senkron_dalli.py`, `tests/test_yonetici_isleri.py`,
`tests/test_cihaz_kart.py`, `tests/test_ozel_bayrak.py`.

**S-129: kasa klasörü `~/bellek-vault`; eski `~/bellek`'ten seçici, geri alınabilir taşıma (2026-12-12, 0.79.0).**
Proje sahibi kararı: kişisel kasanın klasör adı (`~/bellek`) motorun kendi deposunun adıyla aynıydı; GitHub'daki kasa
deposu zaten `bellek-vault` adını taşıyordu. Ad karışıklığı tek başına sızıntı değildir (motor kasayı adla değil
`.bellek-vault` işaretiyle tanır, gönderim kapıları uzak deponun gizli olduğunu doğrular), ama yanlış klasörde yanlış
uzağa bağlanma riskini büyütür. Kararlar: (1) **Varsayılan ad**: hedefsiz `setup` sırasıyla içinde bulunulan kasayı,
`config.json`'daki kasayı, eski kurulumun `~/bellek` kasasını kullanır; hiçbiri yoksa `~/bellek-vault` kurar. INSTALL
bloğu eski `~/bellek` kasasını görürse onu hedef verir: mevcut kurulum hiçbir durumda ikinci bir kasa açmaz. (2)
**Taşıma isteğe bağlı ve yalnız insan terminalinden** (`bellek kasa tasi`): önce plan basılır, `TASI` yazılmadan bir
şey yazılmaz; ajan yalnız `--kuru` planı görür. Taşıma git ile yapılır (`clone --no-local` + tüm dal/etiket/uzak
izleme dalları + depo yerel ayarı) ve kaynakla birebir doğrulanır (HEAD, `ls-files -s`, ref listesi, temiz çalışma
ağacı, `fsck`). (3) **Seçici, silmeyen taşıma**: git'in izlediği her şey geçer (hafıza eklenerek tutulur; taşımada
ayıklamak hafızayı sessizce kaybettirir ve silme GitHub'a/öteki cihazlara yayılır). İzlenmeyenlerden yalnız
`kasa.TASINAN_DURUM` geçer: açık kurcalama kayıtları (`git-taban.json`), gizlilik doğrulaması, gece/bakım durumu,
ücretli LLM karar önbellekleri, vektör önbelleği (SQLite yedekleme API'siyle), extra kurulum kaydı. Arama indeksi,
eski oturumlar, iç hata günlüğü, kilitler, eski motor kopyaları, önbellekler, reflog/stash/ulaşılamayan nesneler ve
git kancaları ESKİ klasörde kalır; hiçbir şey silinmez, eski klasör kullanıcı karar verene kadar yedektir. İzlenmeyen
başka dosya ya da commit edilmemiş değişiklik varsa taşıma durur (izlenmeyen için `--izlenmeyen-kalsin` açık seçimdir).
(4) **Ayar dosyaları**: `config.json` (`vault` yeni, `vault_eski` eski yol), `~/.config/bellek/*`, systemd/launchd
zamanlayıcıları, global ajan kancaları, Telegram yönlendirici ve güvenlik ayarı önce yedeklenir sonra yeni yola
çevrilir; her yazım `~/.config/bellek/tasima.json` günlüğüne yedeğiyle girer. Kabuk dosyaları ve ajanların kendi
ayarları (`~/.claude.json`, OpenCode/OpenChamber) değiştirilmez, eski yolu anan satırları listelenir. Windows Görev
Zamanlayıcısı için yeniden kurma komutu söylenir. (5) **Taşınmış klasör**: `.bellek-tasindi.json` işareti; motor
orada komut çalıştırmaz (yeni yeri söyler), bağlam/kayıt kancaları susar, PreToolUse kapısı çalışmayı sürdürür;
`setup` oraya kurmaz. İndeks kayıtlardaki eski kasa içi mutlak yolu yeni kasaya çevirir (kayıt yeniden yazılmaz).
(6) **Denetim ve geri dönüş**: `bellek kasa denetle` yapılandırmayı, işaretleri ve kalan eski yol izlerini doğrular;
`bellek kasa geri` yeni kasadaki commit'leri eskiye ileri sarar (yalnız ata ilişkisi varsa), sonradan değişmemiş ayar
dosyalarını yedeğinden geri koyar, değişmişleri elle bakılmak üzere listeler; hiçbir klasörü silmez. (7) **Koruma
açıkları kapandı**: kasanın bir uzağı motorun kendi deposunu (`turkerinal/bellek`, `turkerinal/bellek-extra`,
yapılandırılmış motor kaynağı) gösteriyorsa `doctor` ağsız HATA verir, `senkron` fetch'ten önce durur, otomatik senkron
kapanır; ajanın kasa izi taşıyan (kökte `.bellek-vault`, ya da `policy.json` + `notes/<yıl>/`) bir depoyu herkese açık
ya da görünürlüğü bilinmeyen uzağa göndermesi `pushgate`te reddedilir; `scripts/yayin_gizlilik.py` motor yayınında kasa
izini bulgu sayar. **Reddedilen seçenekler:** eski kasayı kendiliğinden taşımak (kullanıcının çalışan kurulumunu
habersiz değiştirir); klasörü `mv` ile taşımak (seçici değil, doğrulanamaz, yarıda kalırsa iki yarım klasör); taşıma
sırasında izlenen eski kayıtları ayıklamak; eski klasörü silmek; kabuk dosyalarını otomatik düzeltmek; git `pre-push`
kancası (motor kancaları bilerek kapatır, `vcs.SAFE_CFG`). *Öldürücü:* `tests/test_kasa.py`, `tests/test_layout.py`,
`tests/test_install_doc.py`. *Sonra:* kendiliğinden taşıma S-130, eski klasörün silinmesi S-131 ile değişti.

**S-130: eski `~/bellek` kasası kurulum ve güncellemede sorusuz taşınır (2026-12-12, 0.80.0).** Proje sahibi
kararı: S-129'daki "taşıma yalnız insan terminalinden, `TASI` yazılınca" kuralı kaldırıldı; yeni sürüme geçen herkes
`~/bellek-vault` yapısıyla ilerler. `setup`, `update` ve `guncelleme uygula` sonunda `kasa.otomatik_tasi` çalışır.
Aday yalnız eski varsayılan yoldaki (`~/bellek`), taşınmamış, `kasa geri` ile geri alınmamış ve `config.json` ile
çelişmeyen kasadır. Taşıma S-129'daki seçici, doğrulanmış yolla yapılır; plan bir engel bulursa (commit edilmemiş
değişiklik, izlenmeyen dosya, git dışı kasa, korumalı yapılandırmada açıklanmamış değişiklik, dolu hedef) taşıma
zorlanmaz, eski klasöre dokunulmadan ertelenir ve çıktıda söylenir. `update`'te taşıma yeni motorla alt süreçte
çalışır (`kasa tasi --oto`); OpenChamber/ortak ayar tazelemesi ve `guncelleme uygula`'nın `doctor` adımı yeni kasada
yapılır. `BELLEK_KASA_OTO=0` otomatiği kapatır. `kasa tasi` artık onay sormaz. *Öldürücü:* `tests/test_kasa.py`
(`Otomatik`).

*Ek (2026-12-13, eski geliştirme kopyasından kurtarıldı):* S-130 ilk olarak dizüstündeki geliştirme kopyasında
yazılmış, bu kayıt GitHub'a hiç ulaşmamıştı. O kayıttaki **reddedilen seçenekler:** `SessionStart` kancasında taşıma
(kanca zaman bütçesini aşar, açık oturumun altından klasörü çekip oturumu susturur); `doctor` içinde taşıma (salt
okunur sözleşmesini bozar); otomatik taşımada `izlenmeyen_kalsin=True` (kullanıcının izlenmeyen notunu eski klasörde
sessizce geride bırakır); 0.79.0'ın eski `cmd_update` sürecinden yan etkiyle taşıma (eski `guncelleme uygula` hemen
ardından `doctor --vault ~/bellek` koştuğu için güncellemeyi kırar). **0.80.0'da kaydedilen sınır:** `<0.80.0`
sürümünden eski gömülü `./bellek guncelleme uygula` ya da `./bellek update` ile ilk güncellemede eski süreç kodu
bellekte olduğu için yalnız yeni motor gömülür; sonraki `update`, `guncelleme uygula`, `setup` ya da `kasa tasi`
çağrısı taşımayı yürütür. O kopyanın ek sınamaları `tests/test_kasa.py` içinde `AutoMove` sınıfındadır; eski klasörün
korunduğunu varsayan yerleri S-131'e göre çevrildi.

**S-131: doğrulanan taşımadan sonra eski kasa klasörü silinir (2026-12-12, 0.81.0).** Proje sahibi kararı: yeni
sürüme geçen herkes tek bir `~/bellek-vault` klasörüyle ilerlesin; geride kalanlar (indeks, oturum dosyaları, iç hata
günlüğü, kilitler, eski motor kopyaları, önbellekler, geçici/yedek dosyalar) taşınmaz. S-129'daki "eski klasör silinmez"
kuralının yerini alır. `kasa.eski_sil` yalnız `tasima.json` günlüğü `tamam` olan taşımanın eski klasörünü siler ve
önce `silme_engelleri` ile şunları doğrular: gerçek klasör (bağlantı değil), ev dizini/kök ya da yeni kasayla iç içe
değil; içinde yeni kasayı gösteren `.bellek-tasindi.json` var; yeni kasa sağlıklı; `denetle()` geçiyor; eski klasörde
izlenen dosya değişmemiş, izlenmeyen dosya ve `refs/stash` yok; eski klasörün her dal/etiket/uzak izleme ref'inin nesnesi
yeni kasada var ve commit ise yeni kasanın bir ref'inden ulaşılıyor; git'in yok saydığı dosyalar yalnız bilinen
türetilmiş/geçici yerlerde (`.index/`, `.locks/`, `.bellek/`, `__pycache__`, `*.tmp`, `*.bak.*`, işletim sistemi
artıkları) — kullanıcının kendi kalıbıyla gizlenen dosya silmeyi durdurur; Linux'ta çalışma dizini eski klasörde olan
başka süreç yok (bu sürecin kendisi, onu başlatan zincir ve aynı komut hattındaki kardeşler sayılmaz; açık ajan
oturumu ya da sunucu silmeyi erteler). Bir engel varsa hiçbir şeye dokunulmaz, neden söylenir, sonraki `update`/`setup`
ya da `bellek kasa temizle` yeniden dener. Silme iki adımdır: günlüğe niyet yazılır, klasör aynı üst dizinde
`.<ad>.siliniyor-<rastgele>` adına tek adımda çevrilir (olmazsa — Windows'ta kullanılan dosya — hiçbir şey değişmez),
sonra kaldırılır; yarım kalan kaldırma, kopyanın taşındı işareti doğrulanarak sonraki denemede tamamlanır. Silmeyi
kendi kodunu silmeyecek süreç yapar: `update` en sonda yeni kasanın motoruyla alt süreçte (`kasa temizle`) çalıştırır;
0.79/0.80 `update`'leri yeni motoru en son `ortak --uygula` ile çağırdığı için o komut da, yalnız yeni kasada
çalışırken, bekleyen eski klasörü siler (taşıma orada yapılmaz). `guncelleme uygula` yeni yeri işaret silinmişse
günlükten bulur. Silindikten sonra `kasa geri` açık bir iletiyle durur. `BELLEK_KASA_ESKI_KALSIN=1` ya da
`--eski-kalsin` eski klasörü bırakır; `BELLEK_KASA_OTO=0` taşımayı da silmeyi de kapatır. **Reddedilen seçenekler:**
silmeyi bir sonraki güne ertelemek (kullanıcı tek klasör istedi; doğrulama zaten içerik eşitliğini arar); eski klasörü
çöp kutusuna taşımak (platforma göre değişir, yer kaplamaya devam eder); `shutil.rmtree` ile yerinde silmek (yarıda
kalırsa eski adın altında yarım kasa kalır). *Öldürücü:* `tests/test_kasa.py` (`EskiSilme`).
*Ek (0.81.1):* ilk gerçek silmede eski klasörde açık kalmış bir ajan oturumu (kapı kancası, MCP sunucusu)
`log/` altına satır yazıp silmeyi erteledi ve `update` 0.80 motoruyla çalıştığı için neden görünmedi. İki değişiklik:
`audit._append_line` taşınmış kasanın `log/` satırını yeni kasaya ekler (yeni kasa sağlam değilse düşürür) — günlük
türetilmiş veri sayılmaz, satır kaybolmasın diye silinebilir listesine alınmadı; ertelenen silmenin nedeni ve zamanı
`tasima.json` içinde `eski_silme` alanına yazılır, `kasa denetle` ve `doctor` onu gösterir. *Öldürücü:*
`tests/test_kasa.py` (`test_deferral_reason_is_recorded_and_shown`, `test_log_lines_of_a_session_left_in_old_go_to_new`).

**S-132: cihaz parçaları kasada `age` ile şifreli yedeklenir (2026-12-12, 0.82.0).** Proje sahibi kararı: laptop
kurtarma sınaması yalnız GitHub'la 52 öğeden 25'ini getirdi; cihaz kimliği, `~/.config/bellek`, Telegram
belirteci/ayarı/eşleşmesi/kuyruğu, MCP girişleri ve kayıtları, elle eklenen skill'ler ve proje klasöründe
gönderilmemiş iş yalnız yerel yedekteydi. Bunlar kasada (`cihaz-yedek/`, ayrı depo değil: otomatik senkron ve gizlilik
doğrulaması zaten orada) şifreli durur; proje klasörü büyük olduğu için yalnız kasaya bağlı projelerin uzağında
olmayanlar pakete girer, öbürleri yalnız bilgi listesidir. Sırlar gizli depoda bile düz yazı durmaz: kasayı misafir
oturumlar ve her ajan okur. Şifreleme açık anahtarlıdır (`age`, X25519): yedek almak yalnız açık anahtarı ister, bu
yüzden senkron parola sormadan paketi tazeler; gizli anahtar kullanıcının parolasıyla (`age -p`, scrypt) kilitli
olarak kasada durur, parola yalnız `age`'in kendi isteminde, kullanıcının terminalinde yazılır (`anahtar` komutu
ajan ortamında çalışmaz). Değişmeyen içerik yeniden şifrelenmez: düz içeriğin özeti yalnız cihazda
(`~/.local/state/bellek/cihaz-yedek.json`) durur, kasaya özet yazılmaz. Geri yükleme farklı olan var olan dosyanın
üstüne `--ustune` olmadan yazmaz, servis etkinleştirmez, eksik bağlı projeyi kayıtlı uzaktan klonlar. Motor stdlib
kalır; `age` dış programdır, yoksa komut kurulum satırını söyler, senkron sessiz geçer. **Reddedilen seçenekler:**
şifresiz gizli depo (kasayı okuyan her oturum ve depoya erişen her uygulama sırları görür); yalnız parolayla
simetrik şifreleme (her otomatik yedek parola isterdi); gizli anahtarı yalnız parola yöneticisinde ya da kâğıtta
tutmak (kullanıcı tek parolayla geri kurulumu seçti; kâğıt kopyası önerilir); bütün proje klasörünü yedeklemek (çok
büyük, kod zaten uzak depolarda). *Öldürücü:* `tests/test_cihazyedek.py`. *S-133 ile şifreleme `age`'den
stdlib'e geçti; yukarıdaki `age` ayrıntıları yerini S-133'e bıraktı.*

**S-133: cihaz yedeğinin şifrelemesi yalnız Python standart kitaplığıyla (2026-12-12, 0.83.0).** Proje sahibi
kararı: sistem Linux ve Windows'ta ek program olmadan çalışmalı; `age` her cihazda kurulum istiyordu ve laptopta ilk
denemede yalnız genel son satırını göstererek başarısız oldu. `bellek/sifre.py`: X25519 (RFC 7748; elle yazılı tek
parça, RFC test vektörleri ve 1000 tur vektörüyle sınanır) + HKDF-SHA256 (RFC 5869) + SHAKE256 akışıyla XOR + HMAC-
SHA256 (önce şifrele sonra doğrula). Her paket yeni geçici anahtarla şifrelenir, akış yeniden kullanılmaz. Gizli
anahtar scrypt (n=2^17, r=8, p=1; Python'da yoksa PBKDF2-SHA256 600 000 tur, seçilen yöntem dosyada yazılı) ile
kilitlenir; etiket başlığı da kapsar, açılan anahtar açık yarısıyla karşılaştırılır. Parolayı komut satırı
`getpass` ile kullanıcının terminalinde sorar (Windows konsolunda da çalışır); modül parola sormaz. 64 MB paket
yaklaşık yarım saniyede şifrelenir. **Reddedilen seçenekler:** `openssl` (Git for Windows içinde gelir ama PATH'te
değildir, sürüme göre `cms`/`enc` seçenekleri ve doğrulamalı kip değişir, macOS'ta LibreSSL'dir); `gpg` (Git for
Windows'ta da var ama anahtarlık ve pinentry cihaza durum ve etkileşim ekler); saf Python AES/ChaCha20 (64 MB için
dakikalar sürer); yalnız parolalı simetrik şifreleme (her yedek ya parola ya da cihazda gizli anahtar isterdi).
*Öldürücü:* `tests/test_sifre.py`, `tests/test_cihazyedek.py`. *S-134 ile şifreleme kaldırıldı; `sifre.py`nin mühür bölümü
S-210'da başka bir iş için geri geldi.*

**S-134: cihaz parçaları kasada düz durur; parola ve şifreleme yok (2026-12-12, 0.84.0).** Proje sahibi kararı:
parola gereksiz bir özellik oldu; ayrı yedek istenmiyor, tek uzak depo gizli `bellek-vault` olacak ve hangi cihaza
klonlanırsa oradan devam edilecek; belirteçler ve ayarlar da kasaya konacak (risk iki kez anlatıldı: kasayı okuyan
her oturum, web misafiri dahil, düz belirteci görür). `sifre.py`, `anahtar` ve `dene` kaldırıldı; parçalar
`cihaz-yedek/<cihaz>/dosyalar/` altında düz, kipler `kipler.json`da. Yalnız baytı değişen dosya yazılır, kaybolan
silinir; geri yükleme ve her `al` kasadaki kopyayı 0600'e çeker (git kip tutmaz). Sır taraması yalnız `.bellek-vault`
işaretli depoda ve yalnız `vcs.SIR_SERBEST` önekinde atlanır (commit kapısı, gelen commit incelemesi, push öncesi
tarama); kasanın geri kalanı ve başka depolar eskisi gibi taranır; aynı içerik kasanın başka yerinde de varsa
taranır. Kasa yalnız private doğrulanmış uzağa gider (S-75 aynen). Kendi kimliği olan cihaz başka cihazın
kimliğini `--ustune` ile de almaz. Aynı sürümde bağlı proje tespiti daraltıldı: 0.83.0 256 KB altındaki her dosyada
proje yolu arıyordu, Telegram günlüğü ve Claude'un proje başı MCP kayıtları 20 projeyi bağlı gösterdi ve laptopta 296
MB'lık paket çıktı (235 MB'ı uzağı olmayan tek projenin bundle'ı). Artık yalnız kaynak klonu, servis birimleri
(`.service/.timer/.path/.socket`) ve `bagli-projeler.txt`; payı 16 MB'ı aşan bağlı proje yalnız listede kalır.
Ayrı komut da yok (kullanıcı: gereksiz): `bellek sync` tanıtılmış cihazda toplar (`otomatik`, 30 dakika), `bellek
setup` yeni klonda geri kurar (`kurulumda_geri`). Setup yalnız tanıtılmamış cihazda ve kasada tek cihaz varsa
kendiliğinden kurar; öbür durumlar `setup --cihazdan <id>` ister. Kurulu cihazda kendiliğinden kurmaz: kullanıcının
sildiği parça kasadan geri gelmesin. **Reddedilen seçenekler:** ayrı gizli yedek deposu (kullanıcı tek depo istedi);
parçaları her cihazda elle kurmak (kullanıcı klonla gelmesini seçti); `bellek cihaz-yedek` komutu (kullanıcı istemedi). *Öldürücü:* `tests/test_cihazyedek.py`.

**S-135: cihazdan cihaza iş; bulut oturumu kendiliğinden misafir (2026-12-13, 0.85.0).** Proje sahibi isteği:
"beyin ortak, beden çok cihazda": cihazlar senkron dosyalar üzerinden birbirine iş versin, karşı tarafta komut
çalıştırsın, her cihaz kendi kimliği ve dalıyla, anlaşılır adlarla ilerlesin. Kararlar: (1) İş kasada
`isler/<is-id>/` altındadır; `is.json`u yalnız veren, `sonuc.json` ve `cikti.txt`yi yalnız hedef yazar (tek yazar:
dallı modda çakışma yok). İş kimliği ve commit iletileri okunurdur (tarih-saat-hedef-başlık; "X iş verdi → Y",
"Y işi bitirdi ← X"); iletiler `Bellek-Is` ve `Bellek-Cihaz` izini taşır. (2) İki tür: `komut` (argv, kabuk yok,
kasa kökünde, zaman aşımı, çıktı 64 KB ve sırlar maskeli) ve `not` (ajana yazılı iş; hiçbir şey çalışmaz). (3)
Komut işinin asıl sınırı hedef cihazın YEREL iznidir (`~/.config/bellek/isler.json`, kasaya ve cihaz yedeğine
girmez; kasaya yazabilen biri izni genişletemesin): `kapali` varsayılan, `onayli` her komutta insan onayı
(etkileşimli terminal + onay penceresi), `bellek` izinli gönderenden salt bakım komutları sorusuz, `serbest`
izinli gönderenden her şey sorusuz; gevşetmek insan onayıdır. (4) Köken denetimi: gönderen kayıtlı ve çıkarılmamış
olmalı, iş dosyasını ekleyen ve değiştiren her commit gönderenin izini taşımalı; süresi geçen (varsayılan 24 saat)
ya da sonucu olan iş çalışmaz. Bu imza değildir: depoya yazabilen biri izi taklit edebilir; bu yüzden sorusuz
çalıştırma yalnız açıkça izinli gönderene ve yerel izinle açılır. (5) Misafir (bulut) cihazda yerel izin kalıcı
değildir; orada komut yalnız iş kimliği ve `--onayla` ile, ajanın kendi kararıyla çalışır, sonuçta
`onay: misafir-ajan` yazar. (6) Claude Code bulut oturumu (`CLAUDE_CODE_REMOTE=true`, ortam türü `cloud…`)
`BELLEK_CIHAZ` verilmese de misafir `duet-web`tir (dal `cihaz/duet-web`), eski makine damgası `eski` olarak kalır:
önceden makine adı her bulut makinesinde aynı olduğundan tanıtılmamış ama misafir olmayan bir cihaz sayılıyor,
özel kayıt varsayılanı açık kalıyordu. **Reddedilen:** iş dosyasını imzalamak (stdlib'de açık anahtar imzası yok;
paylaşılan gizli anahtar kasa ve cihaz yedeği üzerinden sızar); kasadaki bir ayarla sorusuz çalıştırmayı açmak
(kasaya yazabilen her şey açabilirdi); kabuk dizesi (argv daha az şaşırtır, boru gerekirse açıkça `bash -c`).
(7) `cihaz.bul` önce tam kimliği, sonra etkin kaydı, en son çıkarılmış kaydı döndürür: aynı adlı eski bir kayıt
bugünkü cihazın önüne geçmesin.
*Öldürücü:* `tests/test_isler.py`.

**S-136: yönetici birleştirme zamanlayıcısının aralığı seçilir (2026-12-13, 0.86.0).** Proje sahibi isteği: laptop
(yönetici) cihaz dallarını ve öbür cihazlardan gelen işleri 5 dakikada bir alsın. Karar: `bellek sync --zamanlayici
kur --aralik <dk>` (5–60, varsayılan 10); yeniden kurmak aralığı değiştirir, `durum` kurulu aralığı okur. Kurmak
yine yalnız kullanıcının terminalinden. **Reddedilen:** 5 dakikanın altı (kanca aralığı 120 sn, oturum açıkken
zaten daha sık birleşir; daha sık zamanlayıcı yalnız ağ ve pil yer); aralığı kasadaki bir ayarda tutmak (aralık
o makinenin görevidir, kasaya yazabilen her şey değiştirmesin). *Öldürücü:* `tests/test_senkron_dalli.py`
(`test_aralik_her_platformda`, `test_aralik_siniri`, `test_zamanlayici_kur_aralik_gecer_ve_sinirli`).

**S-137: küçük yakın anlam listesi sorguya alternatif olarak girer (2026-12-13).** Proje sahibinin gerçek soru setinde
(25 soru, sözcüksel, ilk 5) 0.76.0 ve 0.86.0 19 isabetteydi; kalan 6 kaçırmanın 5'i aynı kavramın ikinci adıydı
(soru "virüs", kayıt "zararlı yazılım"; "internet"/"web"; "cevap"/"yanıt"; "kıyaslama"/"değerlendirme";
"geçici"/"/tmp"), altıncısı proje kapsamlı bir kaydın genel kapsamdan sorulmasıydı (tasarım gereği görünmez).
S-78 450 gruplu genel sözlüğü kör holdout'ta etkisiz bulmuştu; o sözlük her türlü eşanlamı tutuyordu. Bu kez
yalnız bir sınıf alındı: bilgisayar ve ajan kullanımında aynı şeyin Türkçe ve İngilizce/yerleşik adı (55 grup,
`bellek/yakinanlam.py`). Kurallar S-78 ile aynı: eşanlam sorgu teriminin alternatifidir, kapının saydığı terim
sayısı değişmez; ağırlık `yakin_anlam_agirlik` = 0,8 (asıl sözcüklü kayıt önde kalır; 0,9'luk açık sorgu tek terim
eşiğinin altında, alternatif tek başına açık kapıyı açmaz); çok sözcüklü üye ancak bütün terimleri kayıttaysa
eşleşir; budayıcının ≤3 harfe kısalttığı kök atılır. Yalnız sorgu tarafı: indeks ve terim parmak izi değişmez.
Ölçüm (vektörsüz): gerçek set 19 → 23 (CLI ve kanca); donmuş ikinci set 15/15, MRR 0,956 → 0,956; cevapsız 10 soruda
sonuç dönen CLI 2 → 2, kanca 0 → 0; fixture 57/57; holdout 1–5 hiçbir bantta düşmedi, holdout 2 etiketli korpusta
paraphrase 0,07 → 0,10. Uyarı: gerçek set 0.75.0 ayarında da kullanılmıştı ve gruplardan beşi o kaçırmalara bakılarak
seçildi; bağımsız kanıt yalnız holdout'lar ve ikinci settir. Kalan kaçırma "geçici dosyalar" ↔ "/tmp, RAM": kayıtla
ortak tek kavram var, kapı iki ister. **Reddedilen:** eşanlamı ayrı terim saymak (kapıyı şişirir, S-07 dolgu
sorunu); kök budayıcıya -lAmA eki eklemek (indeks terimleri değişir, tüm kasalar yeniden kurulur; "kıyaslama" grupla
karşılandı). *Öldürücü:* `tests/test_recall_yakin_anlam.py`.

**S-128 ek (2026-12-13, 0.87.0): uydu yöneticinin motor güncellemesini bulgusuz alır.** 0.85.0 → main denemesi:
yönetici `bellek update` yapınca uydu ana dalı alırken motor, başlatıcı, host ve skill yollarının (31) hepsi "motor
dışı commit" bulgusu oldu; P3 ("yeni motor senkronla gelir") her güncellemede her uyduda doctor HATA'sı bırakıyordu,
etkileşimli terminali olmayan uydu kapatamıyordu. Karar: uydu ana daldan gelen motor yazımı yolunu (`ENGINE_WRITES`,
`policy.json` hariç) yola dokunan her commit `bellek: ` konulu ve yalnız yöneticinin damgasını taşıyorsa, yönetici
aralığın iki ucunda aynıysa ve uçtaki içerik o commit'inkiyse bulgu saymaz; eski motorun açık bıraktığı böyle
bulgular sonraki senkronda kapanır. Güven sınırı yöneticinin ana dal denetimiyle (`doctor` eski motor uyarısı) aynıdır:
damga. Gizli bilgi bulgusu hiç düşmez; başka cihazın damgası ya da elle commit bulgu kalır. *Öldürücü:*
`tests/test_senkron_uydu_motor.py`.

**S-138: süpersede zinciri ekleyerek kısaltılır; doctor zincirin başını adlandırır (2026-12-13, 0.87.0).**
Ölçüm (gerçek bir kasa): elle `--supersedes` ile kurulan 181 zincirden 6'sı ≥5 halka (en uzunu 13: adım adım
düzeltilen bir skill), doctor uyarısı eşiği geçen ESKİ ara halkaları alfabetik ilk beşiyle adlandırıyordu (asıl
düzeltilecek baş görünmüyordu) ve motorda zinciri kısaltan resmi yol yoktu. Arama etkilenmiyordu (yalnız etkin
kayıt döner). Kullanıcı kararı (2026-12-10): eşik yükseltilmez, denetim gevşetilmez, zincir meşru tarihçedir. Kararlar:
(1) Doctor kuralı 6 zincir BAŞINI (kimsenin geçersiz kılmadığı halka) uzunluğuyla ve zincir sayısıyla bildirir;
eşik (`chain_depth_warn`) ve aynı anahtarlı zaman çizgisi muafiyeti aynıdır, döngü ayrı uyarıdır. Uyarının çıkma
koşulu değişmedi: ≥eşik derin bir ara halka her zaman ≥eşik derin bir baş (ya da döngü) demektir. (2) Kenar
birleştirme: `bellek zincir birlestir <baş>` başı AYNI metin, kaynak ve yazarla yeniden yazar; yeni kayıt zincirin
bütün eski halkalarını doğrudan geçersiz kılar (tek tarihçe kenarı). Başı bütün geçmişini doğrudan kapsayan
zincir 2 sayılır; sonra eklenen her elle halka yeniden sayılır, zincir yeniden uzarsa uyarı geri gelir. Varsayılan
kuru çalıştırmadır, yalnız `--uygula` yazar; hiçbir eski dosya değişmez ya da silinmez, kendiliğinden (gece
turunda) birleştirme yoktur. Döngü birleştirilemez. Aynı içerikli yazım normalde no-op'tur; yalnız bu komutun iç
bayrağı ve yinelenen kayıt geçersiz kılınanlar arasındaysa yazılır. Kullanıcının dersi kullanıcının sözü kalır
(S-98 `konu ata` gibi birebir kopya); farklı metinli kullanıcı kaydını kapsayan birleştirme yine reddedilir. (3)
Okuma sırasında sona çözme: `bellek show <eski-id>` geçersiz kılınmış kayıtta `latest` alanında zincirin ucundaki
kayıt(lar)ı gösterir (yalnız geçersiz kılınmış kayıtta; öbür çıktı aynı). `bellek zincir` salt okunur ölçümdür.
**Reddedilen:** eşiği yükseltmek ya da birleşik zinciri saymamak (kullanıcı kararı; gerçek döngü/çelişki gizlenir);
eski halkaların `supersedes` alanını yeniden yazmak (D13/D14: authored kayıt değişmez); yeni bir kayıt türü ya da
durum kararı (kayıt biçimi değişirdi; mevcut `supersedes` alanı yeter); gece turunda kendiliğinden birleştirme
(kasa kayıtlarını kendiliğinden yazmak). *Öldürücü:* `tests/test_zincir.py`.

**S-139: ekrandaki onaylar Telegram'dan iki aşamalı verilebilir (2026-12-13, 0.87.0).** Proje sahibi isteği:
PC başında onay gerektiğinde uzaktaysa yalnız Telegram'dan onaylayabilmeli; kiralık uzak PC'de yalnız Telegram açılarak
bellek takılmadan kullanılabilmeli. Karar: `yetki.ask_consent` (tek boğaz) ve Telegram kanallı `commit --onayla`
kullanıcı `bellek uzak-onay kur` ile açtıysa isteği kuyruğa da yazar; yönlendirici düğme + PIN ile yanıtlar, PIN'i
motor doğrular (scrypt). İlk gelen kazanır; masaüstü/terminal yoksa yalnız uzak kanal sorar. Varsayılan kapalı,
açma/kapatma yalnız insan terminali; istek tek kullanımlık, 10 dk, içerik özetine bağlı; istek başına 3, 15 dk'da 5
yanlış PIN sınırı; her olay denetimde. Uzak onay kurulu değilken Telegram'ın eski tek düğmeli `commit --onayla`
kanalı geri uyumluluk için aynen çalışır. Kalan risk (aynı kullanıcıyla keyfi kod çalıştıran süreç ayarı yeniden
yazabilir) belgede; savunması kabuk kapısının sır okuma sınıfıdır (kapının kipi değiştirilmedi).

**S-140: motor dışı commit'in bulgusunu ajan da geri alır, kapı gevşemeden (2026-12-13, 0.88.0).** Bulgu (laptop): görev
notu motorun commit'iyle yazıldı, bir dakika sonra motor dışı bir commit notu elle değiştirdi; doctor "motor dışı
commit" ve D14 HATA verdi. Stop ve doctor ajana `git revert` / `git checkout <taban> -- <yol>` öneriyordu, kabuk
kapısı ikisini de (`.git/` yazımı) engelledi; `commit --geri-al` yalnız commit'lenmemiş değişikliği tanıyordu,
`--onayla` notları bilerek kapsamaz (D14). İş kullanıcının terminaline kaldı. Karar: `bellek commit --geri-al <yol>`
commit'lenmiş bulguyu da kapatır. Plan yalnız açık motor dışı commit kaydındaki yollardan ve HEAD sürümü köken
satırıyla tutmayan nottan (tam yol) kurulur; hedef yalnız güvenilen içeriktir: not için HEAD günlüğündeki son köken
satırının (write/adopt) özetiyle tutan en yeni sürüm (commit'lenmemiş günlük satırı hedef seçtiremez), korumalı/gizli
yol için güvenilen taban. Tabandan sonra yola birden çok commit dokunduysa reddedilir (araya giren değişikliği de
silerdi). Günlük ve `taban` kaydı geri alınmaz. Değişiklik motorun kendi commit'iyle işlenir, günlüğe `geri_al`
satırı düşer; sonuç HEAD'de doğrulanır (açık kaydın kapanması tek başına yetmez). Geçmiş yeniden yazılmaz: motor dışı
commit geçmişte kalır, istenirse yeniden uygulanır. Yarım kalmış `git revert` yalnız revert ettiği commit'in bütün
yolları bulguluysa `git revert --abort` ile bırakılır; başka bir yarım revert'e dokunulmaz, doctor ikisini de HATA
olarak gösterir. Onay istenmez: geri alma yalnız motorun doğruladığı içeriğe döner ve geri alınabilir; onay
(terminal ya da Telegram iki aşamalı uzak onay) şüpheli içeriği KABUL etmek içindir ve `--onayla`da kalır. Kabuk
kapısının izin kümesi değişmedi (kapı `bellek` komutlarını zaten geçirir); kapı `git revert`'i reddederken artık bu
komutu gösterir. `--onayla` not reddinde `--geri-al`ı gösterir ([@z6fk]).

**S-141: uzak onayın güven kaynağı root'a ait ve yeri sabittir (2026-12-14, 0.89.0).** Bulgu: ayarın yeri
`BELLEK_UZAK_ONAY_AYAR`, `XDG_CONFIG_HOME` ve `HOME` ile değişiyordu. Ajan kendi PIN'iyle sahte ayar yazıp motoru ona
yönlendirebiliyor ve `yetki calistir` dahil isteği kendisi onaylayabiliyordu; özellik kurulu olmasa da (ayrı süreçte 3
onay yolu × 3 ortam = 9/9 deneme geçti). Karar: ayar `/etc/bellek-uzak-onay.json`; `kur`/`kapat` terminaldeki insan
kontrolünden sonra dosyayı kullanıcının kendi şifresiyle root olarak yazar. Motor yalnız root'a ait, başkasının
yazamadığı düzenli dosyaya güvenir; ayrı kullanıcı ad alanında güvenmez. Test yolu yalnız süreç içi taklittir, üründe
anahtar yoktur. PIN en az 12 karakter, harf ve rakam. Kalan risk: PIN türevi kullanıcı grubuna okunur; aynı kullanıcıyla
keyfi kod çalıştıran süreç çevrimdışı deneyebilir. Doğrulamayı root yardımcısına taşımak bunu kapatır ama kalıcı bir
root bileşeni ister; seçilmedi.

**S-142: uzak onayda PIN kalktı; basit onay tek düğme, root ve cihaz düğme + 4 haneli kod (2026-12-14, 0.91.0).**
Kullanıcı isteği: basit işler yalnız Onayla ile, tam yetkili işler Telegram'a gönderilen rastgele 4 haneli kodun
aynısını yazınca onaylansın. Sorun: yönlendirici aracılı tek düğmede aynı kullanıcıyla çalışan ajan sokete "evet"
yazıp kendini onaylayabilirdi; 4 haneli kod da sokete karşı kaba kuvvetle denenebilirdi. Karar: motor mesajı Bot
API ile kendisi gönderir, isteğe özel 128 bitlik anahtar yalnız düğmenin `callback_data`sında durur (dosyaya, sokete,
denetime yazılmaz); kod yalnız anahtarla birlikte geçer. Kod seviyesi `baglam.tur` ∈ {yetki, cihaz}. Sınırlar:
istek başına 3 yanlış kod, en çok 3 kod gönderimi, 15 dk'da 5 hata → 15 dk kilit. Root yine yalnız S-48
katalog eylemidir. Bilinen bedel: kod aynı sohbete gelip oraya yazıldığı için yalnız sohbete erişimi kanıtlar
(PIN bilgiyi kanıtlardı); belirteç `/etc` ayarında grup okunur. Yönlendirici 0.8.0 (protokol v2) gerekir; v1 ayarı
kapalı sayılır.

**S-143: ajanın GitHub yazımı, uzak onay açıkken Telegram onayıyla (2026-12-14, 0.92.0).** Kullanıcı her zaman PC
başında değil; bekleyen yayın (etiket, sürüm notu) kapıda takılıyordu. Kullanıcı "kapıyı tamamen aç" yerine "Telegram
onayıyla"yı seçti. Karar: kapı gevşemez; ajanın kabuğundan GitHub yazımı RET kalır. Uzak onay açıkken RET iletisi ajanı
`bellek github-yaz --neden … -- <komut>`a yönlendirir: motor komutu sınıflandırır (düğme / düğme + kod / hiç), sır
dosyası ve vault yolu içeren komutu ve vault gönderimini reddeder, `git push`ta gizlilik taramasını uygular, kullanıcıya
komutun kendisini sorar (`yetki.ask_consent`; ekran ve Telegram, ilk gelen kazanır) ve onayda komutu kabuksuz, bir kez
çalıştırır. Kod seviyesi `baglam.tur = github_kod`. Uzak onay açıkken GitHub uzağına zorla/silen `git push` da RET'tir
(yeni sıkılaştırma, yalnız açıkken); kapalıyken hiçbir davranış değişmez. Hesap ve sır işleri (`gh auth`, `secret`,
`ssh-key`, `gist`…) bu yoldan istenemez. Kalan risk: onaylanan komutun etkisi gerçektir; kod, Telegram sohbetine erişimi
kanıtlar (S-142).

**S-144: üç onay düzeyi tek tabloda; gerçek PIN geri geldi (2026-12-14, 0.93.0).** Kullanıcının amacı: herhangi bir CLI ve
Telegram ile bütün ajan işleri, aşırı koruma olmadan; çoğu iş onaysız ya da tek dokunuşla, yalnız çok tehlikeli iş PIN'le.
Ölçüm (7 gün, 66 benzersiz kabuk reddi yeniden oynatıldı): 64'ü 0.92.0'da da reddediliyordu, çoğu okuma ya da yalnız
metindi. Yeni motorda 49'u onaysız, 11'i tek dokunuş, 6'sı PIN; aynı haftanın 6672 kabuk komutunun
%99,6'sı sorulmadan geçer. Karar: `bellek/duzey.py` tek tablo; kapılar yerinde kalır
ama onaysız işi geçirir, ötekini `bellek iste`ye yönlendirir; `iste` bütün kanallardan sorar, içeriği sabitler, onaydan
sonra yeniden hazırlayıp karşılaştırır ve bir kez çalıştırır. S-142'nin 4 haneli kodu kalktı: aynı sohbete gelip oraya
yazıldığı için belirteci okuyan ajana karşı bir şey kanıtlamıyordu. PIN türevi ve deneme sayacı root yardımcısındadır
(`pinkok`): S-141'in "türev grup okunur, çevrimdışı denenir" riski kapanır; S-141'de seçilmeyen kalıcı root bileşeni artık
bilerek seçildi, çünkü PIN'in anlamı buna bağlı. PIN Telegram'a mesaj olarak yazılmaz; tuş takımının anahtarları rastgele
ve isteğe özeldir (bot belirteciyle güncellemeleri okuyan süreç basışları yine görebilir: OC-2). Ayrıca kapandı: kısaltılmış git seçenekleri (`--del`, `--mir`, `--forc`) riskli sayılmıyordu; uzun onay
metni sessizce kesiliyordu; `GH_REPO` verilince onayda başka depo görünüyordu; onaydan sonra atılan commit gidebiliyordu;
silme denetimi `x=$(…); rm -rf …` satırında silmeyi görmüyordu. `commit --onayla` artık commit'lenmiş not bulgusunu da
kapatır ([@z6fk]); çalışma ağacındaki not değişikliği yine yalnız `--geri-al` ile döner. Gölge sınıflarından
`yikici_silme`, `disari_gonderim`, `odeme` ve yeni `sir_sizdirma` varsayılan olarak zorlanır (ret = onay yolu); `sir_okuma`
gölgede kalır. Yayın öncesi sekiz tur bağımsız inceleme 50 bulgu
verdi, hepsi kapandı (`tests/test_duzey_inceleme*.py`): `iste` başka kasa gösterilerek atlatılamaz; bileşik betikte
gönderim taraması ve insan kapıları çalışır; root komutu kullanıcının yazabildiği kodu çalıştıramaz; `gh`de okuma izin
listesi vardır (tanınmayan iş sorulur); vault'ta izin/kanca dosyasına dokunan git işi PIN'dir; çoklu `pushurl` ve gizli
karakterler onayda görünür. Reddedilen seçenek: kapıları kaldırıp yalnız Telegram'a güvenmek; tek dokunuş aynı kullanıcıdaki süreçten
taklit edilebildiği için geri alınamaz işlerde yetmez. Kalan riskler: docs/RESIDUAL-RISK.md "Approval channel".

**S-146: Telegram'da PIN düzeyi rastgele 4 haneli kodla, PIN kurmadan (2026-12-16, 0.94.0).** Kullanıcı sabit PIN'i kendisinin
belirlemesini istemedi (güvenlik olayı yok, yalnız kullanım): PIN düzeyindeki işte Telegram'a rastgele 4 haneli kod gelsin,
aynısını yazınca (ya da tuşlayınca) onaylansın. Geçmiş: S-142 (0.91) aynı fikri getirmişti; S-144 (0.93) kaldırdı, çünkü kod
aynı sohbete gelip oraya yazıldığından belirteci okuyan ajana karşı bir şey kanıtlamıyordu ve PIN kurulu değilken Telegram
bu işleri hiç onaylamıyordu. Karar: kullanıcının istediği akış geri geldi ama 0.91'in açıklarını taşımadan. Motor kodu
KENDİ üretir (`secrets.randbelow`), yalnız izinli sohbete gönderir, ajana hiçbir yerden vermez (çıktı, istek dosyası, soket
yanıtı, denetim, bellek kaydı), kod mesajı kapanışta düzenlenip sohbetten silinir; kod tek kullanımlık, 5 dakikalık, isteğe ve
sohbete bağlı, istek başına 3 deneme (yazı ve tuş takımı ortak; Onayla'ya yeniden basmak kodu da hakkı da yenilemez),
sabit zamanlı karşılaştırma; kodu tutan süreç `PR_SET_DUMPABLE=0` yapılır. Telegram'a ulaşılamazsa onay çıkmaz; yalnız uzak
kanal varsa açık hata (sessiz bekleme yok). Onayla düğmesi PIN düzeyinde asla tek başına onaylamaz. `seviye` artık `dugme`
ya da `kod`; 0.93'ün PIN tuş takımı Telegram'dan kalktı (PIN yalnız masaüstü/terminal ve `iste` root komutları için isteğe
bağlı). `iste` root komutu gerçek PIN'li yardımcıyı kullandığından Telegram'dan sorulmaz (`baglam.root_pin`). Kabul edilen
risk (OC-2): kod, sohbete erişimi kanıtlar; belirteci okuyup `getUpdates` yarışını kazanan süreç yazılan rakamı görüp önce
gönderebilir, ama yalnız kullanıcının zaten yanıtladığı isteği onaylatır (anahtar+kod+sohbet+özet o isteğe bağlı); başka bir
isteği onaylatamaz, kodu kullanıcı yazmadan öğrenemez. Yönlendirici 0.10.0 gerekir; eski yönlendirici bu motorla eşlenmez.
MINOR sürüm: protokol seviyesi ve kullanıcıya görünen onay akışı değişti.

**S-145: tur ekinde konuların payı sınırlı (2026-12-14, 0.93.0).** Ölçüm (gerçek mesajlar, kasa kopyasında yeniden
oynatma): mesajda adı geçen kalabalık konu (27 kural) eki en yeni kurallarıyla dolduruyor, 421 turun 98'inde arama
bütçesiz kalıyordu. Karar: konular bütçenin en çok 0,67'sini alır (`topic_share_max`); sığmayan konunun kuralları aramada
mesajla ilgisine göre yarışır, gelmeyenler "+N" satırında sayılır. Sınama örneği (45 mesaj, 22'sinde ilgili kayıt
biliniyor): doğru kayıt ilk 5'te 14 → 18, ilgisiz oranı %87 → %81, ekte en az bir doğru kayıt 21 → 20 (genel "bellek
sağlıklı mı" mesajları). Holdout 1-5 değişmedi; konu kaydı içermedikleri için bu değişikliği sınamazlar. Alınmayan:
anlamca uzak sözcüksel isabeti düşürmek (holdout 1 recall@5 0,954 → 0,762). Sınır: tek etiketleyici (ajan), küçük örnek;
eklenen kayıtların yaklaşık beşte dördü hâlâ ilgisiz.

**S-147: rutin otomasyon varsayılan açık (2026-12-16, 0.95.0).** Kullanıcı rutin adımların (kasa push, ek paket kataloğu) elle komut bırakmadan, ilk kurulumdan itibaren kendiliğinden yürümesini istedi. Karar: (1) `senkron.otomatik` anahtarı `policy.json`da yoksa **açık** sayılır; yalnız açık `false` kapatır, okunamayan politika kapalı kalır (fail-closed). Gönderim kapıları aynıdır: private doğrulaması, gizlilik taraması, yalnız fast-forward, zorla yok. (2) `bellek sync` etkileşimsiz ortamda (ajan/zamanlayıcı/servis) TTY aramadan otomatik yoldan gönderir; hata sonucu `senkron durum`/doctor'a yazılır ve çıkış kodu 1 olur. (3) `extra liste/ara/goster` katalog yoksa ya da 1 saatten eskiyse kendiliğinden tazeler, ağ yoksa önbellekten çalışıp bunu söyler; kurulum ve güncelleme katalogu çeker. **Reddedilen:** policy.json'a `true` yazan göç (var olan kasaların politika özetini değiştirirdi); yüklü ek paketleri kendiliğinden güncellemek (paket kodu çalıştırma/geri alma tasarımı ayrı iş). *Öldürücü:* `tests/test_rutin_otomasyon.py` (14 test).

**S-148: yüklü ek paketler kendiliğinden güncellenir (2026-12-17, 0.96.0).** S-147'de ayrı işe bırakılan parça. Karar: (1) yalnız `kur` kaydında sürümü olan paketler; katalogdaki kararlı `X.Y.Z` kurulu olandan sayısal büyükse; eşit/eski/ön sürüm/bozuk yok sayılır. (2) Hedefte `.git` varsa (geliştirme kopyası) ve kayıtsız klasörlerde hiçbir şey yazılmaz. (3) Ezilecek dosyalar yedeklenir, kopya bayt bayt doğrulanır, hata olursa dosya dosya geri alınır; çalışma klasörü pakette olan etkin kullanıcı servisi yeniden başlatılıp doğrulanır, açılmazsa dosya ve servis geri döner. (4) Tetik bellek-servis turundadır (kancada asla); ileti sürüm başına bir kez; hata 1 saat sonra, sürüm başına en çok 3 kez. (5) Varsayılan açık; `extra_otomatik:false` ya da `BELLEK_EXTRA=0` kapatır. **Reddedilen:** paketten kod çalıştırmak (kurulum adımları hâlâ insan onaylı); OpenChamber/OpenCode yeniden başlatma (eklentiler OpenChamber açılışında yüklenir; bu adım insanda). *Öldürücü:* `tests/test_extra_oto.py` (15 test), servis tarafında `EkPaket` (5 test).

**S-149: ajan daha az durur (2026-12-17, 0.97.0).** Karar: (1) tur sonu kurcalama ve gizli bilgi taraması turu engellemez; uyarı claude/codex'te `systemMessage`, agy/opencode'da sonraki tur notu olur, şüpheli yol yine commit'e girmez ve oturumda bir kez bildirilir. (2) prefs `"karar_kapisi": false` iken `install --refresh` AGENTS bloğundaki karar satırını çıkarır ve `bellek-karar` skill'ini "kapalı" taslağıyla değiştirir; `BELLEK_KARAR=0` yalnız tur notunu susturan geçici anahtar olarak kalır. **Reddedilen:** güncelleme bildirimini kapatmak (yalnız gerçekten yeni sürüm varken çıkıyor). *Öldürücü:* `tests/test_karar_kapali.py` (7 test), tur sonu uyarısını bekleyen testler (`helpers.tamper_warned`).

**S-150: otonom mod (2026-12-17, 0.98.0).** Kullanıcı bellek'i uzak sunucuda (SSH, ajan CLI'nin uzak kipi, Telegram, kendi ajanı) masaüstündeki Onayla tuşuna takılmadan kullanmak istedi ve güvenliği düşürmeyi kabul etti. Dört bakış açısıyla (SSH/başsız, Telegram/özel ajan, kolaylık, risk) tartışıldı. Karar: (1) tek ayar `policy.json` `"otonom": "dugme" | "pin"`; korumalı dosya olduğundan ajan kendi açamaz, `dugme` modunda `pin`e de yükseltemez (gevşetme PIN düzeyidir). (2) Tek kesme noktası onay boğazı `yetki.ask_consent`: kapsanan düzeyde hiçbir kanal sorulmaz, evet sayılır; böylece `iste`, commit onayı, öneri, cihaz, GitHub ve root kataloğu birlikte kapsanır. (3) Kapı ajanı yine `bellek iste`ye yönlendirir (gönderim taraması, hedef sabitleme ve tek denetim noktası korunur); yalnız yönerge metni beklemeyi bırakır. (4) İz: `otonom_onay` sayacı (sır maskeli), PIN düzeyinde Telegram bilgisi (beklemez, hatası işi durdurmaz), doctor BİLGİ satırı. (5) Kapsam dışı: `yasak`, PIN yardımcılı root (`root_pin`), `pin`/`uzak-onay` kurulumunun terminal şartı. **Reddedilen:** ortam değişkeni (ajan kendi komutunun önüne yazabilir); `/etc` altında root'a ait dosya (kiralık sunucuda sudo olmayabilir, kullanıcı basitlik istedi); kancanın kapsanan komutu doğrudan geçirmesi (ret noktaları dağınık, `iste`nin denetimleri atlanırdı); cihaza özel ayar (karmaşıklık). **Bilinen:** `--pin` modunda ajan `policy.json`'u ve vault git ayarını da sormadan değiştirebilir; vault gönderiminin başka depoya yönlendirilebilmesi S-151 ile kapandı. *Öldürücü:* `tests/test_otonom.py` (19 test).

**S-151: kasa gönderiminin sabit hedefi (2026-12-17, 0.98.0).** Açık: ajan `GIT_CONFIG_GLOBAL=<dosya> bellek sync` ile (ortam değişkeni ve geçici dosya onaysızdır) `url.<kötü>.insteadOf` vererek kasa gönderimini kendi deposuna yönlendirebiliyordu; gizlilik denetimi yalnız hedefin private olmasına bakıyordu. Otonom `pin` modunda kasa `.git/config`i de sorulmadan değişebilir. Kullanıcı yeni bir onay adımı istemedi. Karar: (1) Kasa senkronunun ağ çağrıları (fetch/push) git ayarını yalnız kasanın `.git/config`inden ve parola veritabanındaki gerçek ev dizininden okur; `GIT_CONFIG_GLOBAL/SYSTEM/NOSYSTEM`, `XDG_CONFIG_HOME`, `HOME`, `GIT_SSH(_COMMAND)`, `GIT_SSH_VARIANT`, `GIT_PROXY_COMMAND`, `GIT_SSL_NO_VERIFY` yok sayılır (`vcs.kasa_env`). (2) Gönderilen depo ilk gönderimde sabitlenir (`.git/bellek-senkron-hedef.json`), yalnız kasada yazılı adres ile git'in gerçekten gideceği adres (`remote get-url --push --all`, gönderimle aynı ortamda; insteadOf/pushInsteadOf uygulanmış) aynı depoysa. Her gönderimden önce gerçek hedef sabitle karşılaştırılır; farklıysa, birden çok hedef varsa, ağ adresi yerel yola çevrilmişse, sabit bozuksa ya da kasada `core.sshCommand`/`core.gitProxy` varsa gönderim soru sorulmadan reddedilir, neden yazılır, `senkron_hedef_red` sayılır. Gizlilik denetimi de gerçek hedefte yapılır. (3) Sabit `.git/` altında: korumalı yol olduğundan ajanın yazması/silmesi `yasak` (PIN değil; otonom modda da geçmez), commit'lenmez (geçmiş geri alınarak eskiye dönmez), `git clean` silmez; `git config --file` JSON'a yazamaz. (4) Değiştirmek yalnız kullanıcının terminalinden: `bellek senkron hedef --sabitle` (yönlendirme varsa reddeder) ya da `bellek git remote <adres>` (eski sabiti siler, ilk gönderimde yenisi sabitlenir). **Reddedilen:** değişince onay sormak (kullanıcı yeni onay adımı istemedi; otonom modda zaten evet sayılırdı); sabiti `policy.json`'a yazmak (gevşetme PIN düzeyidir, otonom `pin` modunda sorulmadan değişirdi). **Bilinen:** ilk gönderimden önce (ya da kullanıcı `git remote` ile adresi değiştirdikten sonra) sabit yoktur; o ilk gönderime kadar kasa ayarını değiştiren ajan hedefi seçebilir. Gerçek ev dizinindeki `~/.gitconfig` (`core.sshCommand`) ve `~/.ssh/config` ile ssh bağlantısını başka sunucuya çeviren, ya da kendi sertifikası ve vekil sunucusuyla TLS'i aradan dinleyen bir ajanı bu karar durdurmaz; aynı kullanıcı olarak çalışan ajana karşı bunun tam çaresi işletim sistemi düzeyinde ayrı kullanıcıdır. *Öldürücü:* `tests/test_senkron_hedef.py` (22 test).

**S-152: düzelen sorunun uyarısı kanıtla hemen kapanır (2026-12-17, 0.99.0).** Sorun: `git_fail` ve `failopen_total` uyarıları nedeni giderildikten sonra da 7 gün doctor'da kalıyordu; kullanıcı düzeldiği kanıtlanan eski kaydın hemen gözden kalkmasını istedi. Karar: (1) `night:llm` arızası, ondan sonra hatasız biten tam gece turuyla (`.index/gece-durum.json`) kendiliğinden kapanır; bakım turu (`--bakim`) yinelenme denetimini koşmadığından kanıt değildir. (2) Diğerleri `bellek hata cozuldu <git_fail|failopen:yer> --kanit "..."` ile kapanır; kanıt zorunludur, `uyari_cozuldu` satırı olarak kalır. (3) Kapanış yalnız kendinden önceki olayları kapsar, sayaç geçmişi silinmez, yeni olay uyarıyı yeniden açar; tarihi okunamayan olay ve gelecek tarihli kapanış gizleme yapmaz. **Reddedilen:** sonraki başarılı commit'i `git_fail` için kanıt saymak (hata yalnız agy sandbox'ında çıkıyordu, aradaki başarılı commit'ler süren sorunu gizlerdi); pencereyi kısaltmak (kanıtsız gizler). **Bilinen:** beyan edilen kanıtın doğruluğu ölçülmez, yalnız kaydı tutulur. *Öldürücü:* `tests/test_uyari.py`.

**S-153: kart denetimi: yinelenen dil kuralı ve eski klon (2026-12-17, 0.99.1).** Bulgu: (1) yanıt dili kaydı kartın ilk satırında tam metniyle yazarken bölümünde de listeleniyor, proje kartında sığmayınca doctor onu "sığmayan kural" sayıyordu. (2) Birden çok klonu olan projede canlı satır ilk alias'tan geliyor, eski klonun sürümünü basıyordu. Karar: (1) tam metni başlıkta olan kayıt bölümden çıkar, enjekte edilmiş sayılır; metin kırpıldıysa ya da dil `prefs.json`dan geliyorsa kayıt bölümde kalır (başlık o zaman kaydın tamamını taşımaz). (2) Canlı satır alias'lar arasında en yüksek sürümü taşıyan depodan gelir, eşitlikte ilk alias. (3) `konu ata` geri alınabilir: aynı içerikli kayıt artık etkin değilse yazım yinelenme sayılmaz (canlıda `--konu -` no-op dönüyordu); başka yazım yollarında yineleme denetimi değişmez. **Reddedilen:** kart bütçesini büyütmek (kanca tavanı, S-65). *Öldürücü:* `tests/test_yanit_dili.py`, `tests/test_pinned_live.py`, `tests/test_konu.py`.

**S-154: kart dolunca kurallar kendiliğinden özetlenir, sığmayanı ilk mesajla gelir (2026-12-17, 0.100.0).** Kullanıcı isteği: kart taşması her seferinde elle çözülmesin; motor kartı genişletsin, yakın kuralları anlamı koruyarak kendiliğinden birleştirsin. Karar: (1) Özet TÜRETİLMİŞ bir görünümdür (`.index/kart-ozet.json`, korumalı yol): asıl kayıt, yazar ve alıntı değişmez (S-138'deki "farklı metinli kullanıcı kaydını kapsayan birleştirme reddedilir" kuralı kayıtlar için geçerli kalır). Üyenin içerik özeti tutmazsa özet kullanılmaz. (2) Yalnız kart doluyken (S-125 payı dahil), güvenilen kayıtlarda, aynı tür + kapsam + konu içinde, 2-3 üye. Üretim iki adımdır (grupla, sonra grup başına yaz): tek istem canlıda 300 sn'yi aşıyordu. (3) Kabul: biçim ve uzunluk, sayı/bayrak/yol/kod/özel adların harfi harfine korunması (dilden bağımsız), boş kayıp ve ekleme listesi, ayrı ikinci doğrulama; bozuk yanıt rettir. (4) Genişleme: kanca tavanı olay başına olduğundan sığmayan tercih/ders ilk mesajın çıktısında ayrı pay (`card_overflow_chars`) ile tam gelir, artanı sonraki mesaja kalır. Doctor yalnız bu pay da aşılınca uyarır. (5) Özet satırı geri yazılırsa yankı sayılır. **Reddedilen:** birleşik kuralı yeni kayıt olarak yazmak (kullanıcının sözü modelin metniyle değişirdi; `night` yazarlı kural ise karttaki "uygula" bölümünden düşerdi); kart bütçesini büyütmek (S-65). **Bilinen:** özet yerel dosyadır, cihazlar arasında eşitlenmez; LLM kurulu olmayan cihaz yalnız genişlemeyi kullanır. Model denetimi anlam korunmasını garanti etmez, olasılığı düşürür. *Öldürücü:* `tests/test_kartozet.py`.

**S-155: süreç geneli `umask` değiştirilmez; süreye sığmayan özet geceyi hatalı saymaz (2026-12-17, 0.100.1).** Tam takım bir kez 295 `PermissionError` verdi: yeni dizinlere yazılamıyordu. Kaynak taramasında sahip bitlerini kapatan tek yer uzak onay isteğiydi (`os.umask(0o177)` … geri al); iki iş parçacığı iç içe girince "eski" değer olarak 0177 okunup kalıcı bırakılabilir. Karar: soket 0700 dizinde açılır, `listen`den önce `chmod 0600` yapılır; vektör sunucusu da aynı. Özet tarafında zaman aşımı `errors` yerine `ozet_takilan` sayılır, aynı grup en çok 2 kez denenir (metni değişince yeniden). Gruplama çağrısının hatası hata olarak kalır: LLM kesintisi gizlenmez. *Öldürücü:* `test_uzak_onay.TestMaske`, `test_kartozet` (iki denemede bırakma).

**S-156: kart özetinin ayrı modeli; agy yalnız burada ve açık seçimle (2026-12-17, 0.101.0).** Gece arka ucunun varsayılan modeli özet yazmada 140-300 sn zaman aşımına uğruyordu. Ölçüm (3 gerçek kural çifti, çağrı başına): agy hydrogen-high 11-36 sn, neon-medium 16-39 sn, hydrogen-low 6-8 sn (100 maddelik sınavda 74: seçilmedi), hydrogen-xhigh tamamlanmadı. Proje sahibi Google tüketici planı riski anlatıldıktan sonra hydrogen-high'ı seçti; S-108'in agy yasağı yalnız bu iş için gevşer. Karar: seçim cihaza özeldir (`~/.config/bellek/ozet-model.json`, 0600), deneme çağrısı geçmeden yazılmaz, CLI'nin mutlak yolu saklanır (zamanlayıcı PATH'inde `~/.local/bin` yok). agy `--sandbox --mode plan` ile, gece kararlarının zincirinden ayrı çalışır; otomatik algılama, `--cli` ve `--zincir` agy'yi yine reddeder. Arızada yedek modele geçilmez: kurallar asıl metinle kalır. Model değişince `takilan` ve `sorulan` sıfırlanır. *Öldürücü:* `test_kartozet.OzetModeli`.

**S-157: zararsız silme sorulmaz, geri alınamaz silme sorulur (2026-12-18, 0.102.0).** Proje sahibinin yeni yönü: basit, işlevsel, az onayla ilerleyen otonom sistem; yalnız çok tehlikeli komut sorulur. Ölçüm (20 gün): `yikici_silme` 26 eşleşme, örneklerin çoğu ajanın kendi geçici dosyaları; `disari_gonderim` ve `odeme` 0. Otonom mod (`dugme`) açılınca iki açık göründü: hedefi çözülemeyen `rm -rf "$X"` tek dokunuş olduğundan sorulmadan çalışıyordu; `ssh makine 'rm -rf …'` hiç görülmüyordu. Karar: (1) hedefi belirsiz silme PIN düzeyidir; ret metni tam yol yazmayı söyler. (2) `ssh` argümanındaki ve heredoc'undaki betik aynı çözümleyiciden geçer; uzak `/tmp` dışındaki özyinelemeli silme ve aygıt yazımı PIN'dir (`uzak_silme`). (3) Proje klasörünün `tmp/` altı ajanın deneme alanıdır: git deposu içerse de onaysız silinir, sembolik bağla dışarı çıkan yol sayılmaz; `PROJE_GIT` ajana bunu söyler. **Reddedilen:** ajanın oluşturduğu klasörleri izlemek (durum tutar, kırılgan). **Bilinen:** `curl … | sh`, `DROP TABLE`, `npm publish`, uzak betik dosyası ve tek dosya silme sorulmaz. *Öldürücü:* `test_iste.TestDuzeyler` (uzak, deneme alanı), `test_otonom.TestIste`.

**S-158: otonom mod yeni kasada varsayılan; yalnız geri alınamaz iş sorulur (2026-12-18, 0.103.0).** Proje sahibi listeyi inceleyip onayladı: e-posta ve `curl … | sh` sorulmaz; tek dosya silme sorulur ama tmp ve benzeri test dosyalarında sorulmaz; veritabanı silme ve paket yayını sorulur. Karar: (1) `setup` yeni kasada `"otonom": "dugme"` yazar; var olan kasa değişmez (S-150'deki ajan yükseltemez kuralı sürer); `--otonom kapali` kapatır. (2) `rm dosya`/`unlink` özyinelemeli silmeyle aynı çözümleyiciden geçer (`dosya_silme`): proje klasörünün içi, git'in geri getirdiği, geçici/üretilmiş yol, `test|tests|deneme` klasöründeki ve `test_*`, `tmp*`, `*.tmp` adlı dosya, sembolik bağ sorulmaz. (3) `veritabani_silme`: istemci argümanı, boru ya da heredoc'taki `DROP`/`TRUNCATE`/koşulsuz `DELETE`/`FLUSH*`; geçici ya da proje içi sqlite sayılmaz. (4) `paket_yayini`; `--dry-run` sayılmaz. Hepsi PIN düzeyidir, çünkü tek dokunuş bu modda sorulmaz. **Bilinen:** SQL dosyasının içi, `npm run` betikleri, programlama dilinden tek dosya silme (`os.remove`) ve `> dosya` ile boşaltma görülmez. *Öldürücü:* `test_iste.TestDuzeyler` (dosya, veritabanı, yayın), `test_otonom.TestKomut`.

**S-159: kullanılmayan dokuz parça kaldırıldı (2026-12-18, 0.104.0).** Proje sahibi projeyi basitleştirme kararı aldı ve ölçülmüş listeyi onayladı. Ölçüm: canlı kasada bellek çalıştıran 125 oturumda `kasa`, `sistem`, `serve`, `ders sina`, `karar sina`, `import-vault`, `backfill`, `advise` hiç çağrılmamış; skill sapma denetiminin baseline'ı hiç yazılmamış. Karar kapısı 2026-12-07 sınavında risk yakalamayı artırmamıştı. Bu kayıt S-111, S-113, S-130, S-131'i ve ders sınavı, skill denetimi, danışman, sunucu, içe aktarma kararlarını geçersiz kılar. **Kalan:** `kasa.py`de yalnız korumalar (motor deposuna bağlanmama, kasa izi, taşınmış klasörde durma); `vault_eski` yol eşlemesi (eski kayıtların kaynak yolları); `ders denetle`, `karar denetle`. **Bilinen:** `~/bellek`teki kasa artık taşınmaz, yerinde çalışır; 0.103 ve öncesinden güncellenen böyle bir kasada eski motor bir kez "taşıma ertelendi" yazar. Skill dosyası `KALDIRILAN` listesiyle silinir (yalnız yerleşik işaretini taşıyan). *Öldürücü:* `test_kasa.Tasinmis`, `test_kasa.Protection`, `test_layout` (eski kasa yerinde), `test_surfaces` (kaldırılan skill).

**S-160: kaldırılan komut çağıranı durdurmaz (2026-12-18, 0.104.1).** Proje sahibi motorun esnek olmasını, kaldırılan bir komutta durmamasını istedi. 0.104.0'da kaldırılan komutlar (`kasa`, `sistem`, `serve`, `import-vault`, `backfill`, `advise`, `ders sina`, `skill denetle`, `karar sina`) tek satır bilgi verir (ne kaldırıldı, yerine ne) ve hiçbir şey yapmadan 0 ile çıkar; `--sistem-kontrol` seçeneği iletiyle yok sayılır. Bilinmeyen komut (yazım hatası) en yakın komutu önerir ama 2 ile çıkar: yanlış yazılmış bir komutun başarılı görünmesi ajanı yanıltırdı. *Öldürücü:* `test_cli.KaldirilanKomutlar`.

**S-161: yıkıcı işler dışında her şey onaysız; sabit PIN kalktı (2026-12-18, 0.105.0).** Proje sahibi: "masaüstünden tek onay ile onaylanabilsin telegramdan da pin kodu girerek onaylanabilsin, yıkıcı komutlar dışındaki herşey zaten onaysız çalışabilsin". Ölçüm (canlı kasa): PIN yardımcısı hiç kurulmamıştı; geliştirme modu test kapısı 5 haftada 19 kez tetiklendi; `sir_okuma` 10 günde 18 kez saydı, hepsi ayar dosyası okuması, hiçbiri engel değildi. **Değişen:** otonom mod tek dokunuşu kapsıyorsa kanca o düzeydeki komutu `bellek iste` aracısı olmadan geçirir (`otonom_gecis`); vault deposundaki git işi, PIN düzeyi ve yasak işler geçmez. PIN düzeyi masaüstünde ve terminalde uyarılı tek onay, Telegram'da S-146 rastgele 4 haneli kod. `pin.py`, `pinkok.py`, `bellek pin` kaldırıldı (çağrısı S-160 yoluyla bilgi verip 0 döner); `bellek iste` root komutu çalıştırmaz (root yalnız `bellek yetki` sudoers kataloğu). Test hatırlatması hiçbir hostta turu durdurmaz. `sir_okuma` gölge sınıfı kaldırıldı (algılayıcı `sir_sizdirma` için kalır). Dört eski denetim belgesi depodan çıktı (v0.104.1'de durur). **Bilinen:** masaüstünde PIN yok: aynı kullanıcıyla çalışan bir süreç sahte onay penceresi açabilir (RESIDUAL-RISK OC-2); Telegram'da kod korunur. *Öldürücü:* `test_duzey_inceleme.TestGhIzinListesi.test_otonomda_tek_dokunus_araciisiz_gecer_yikici_kalir`, `test_gelistirme.TestKapisi`, `test_golge.Modes`, `test_iste.test_root_bu_yoldan_calismaz`, `test_cli.KaldirilanKomutlar`.

**S-162: sudo kapısı Python kodundaki metni çağrı saymaz (2026-12-18, 0.105.1).** Ölçülen yanlış alarm: sürüm notunu yazan `cd … && sed … && python3 - <<'EOF'` betiği, metinde "sudoers" geçtiği için RET aldı; `python3 -c "print('su'+'do …')"` biçimi de. Nedenleri: heredoc gövdesi, satırdaki BÜTÜN programlar Python ya da veri alıcısı değilse çözümlenmiyordu (`sed` ayrı komut olduğu hâlde); `python -c` kodu hiç çözümlenmiyordu. Değişen: heredoc gövdesine yalnız onu alan boru hattının programları bakılır (`_heredoc_sahipleri`); `python -c` kodu `pykod` ile çözümlenir, çözümlenebiliyorsa içindeki metin gizli çağrı sayılmaz, yalnız başlattığı alt süreçler denetlenir (`_python_c`). Opak kod (`exec`), `bash -c`, kabuğa boru, `sudo python` eskisi gibi durur. Bilinen (değişmedi): `cat <<EOF | node` gibi Python dışı yorumlayıcıya giden metin taranmaz. *Öldürücü:* `test_yetki_heredoc.PythonMetniCagriDegil`.

**S-163: sadeleştirme 3. bölüm — kullanılmayanlar çıktı, seslendirme ek pakete (2026-12-19, 0.106.0).** Ölçüm (490 Claude Code ve 285 OpenCode oturumu, kanca günlükleri, kardeş projelerin çağrıları): Kiro, Pi, OMP hiç kanca olayı üretmedi ve kurulu değil; 1.478 kayıtta kişi/rutin/tarih kaydı sıfır; `kullanim` 8, `github-yaz` 0 oturum. Proje sahibinin kararı: Codex (yakında kullanılacak) ve Hermes (yaygın) kalır; cihazdan cihaza iş kalır (yeni cihazlar eklenecek); seslendirme ek pakete; Windows desteği sürer, yalnız gereksizi çıkar; tek CLI yetmeli, öteki entegrasyonlar isteğe bağlı paket olmalı. Değişen: Kiro/Pi/OMP adaptörleri, `pi_extension.ts`, kişisel katman (kart bölümü, kişi tur başı enjeksiyonu, doctor etiket denetimi, `card_dates_*` sabitleri), `bellek kullanim`, `github-yaz` adı, `bellek ses` + `bellek-ses` skill'i (bellek-extra `ses` 1.0.0; yollar aynı), eski araştırma/tasarım belgeleri kaldırıldı. Güncelleme eski host dosyalarını ve skill'leri yalnız bellek işareti taşıyorsa siler, silme motor commit'ine girer (`vcs.KALDIRILAN_HOST_FILES`, `KALDIRILAN_SKILL_DIRS`); o zamana dek host dosyası gibi korunur. Ölçümle düzeltilen: `backup`/`canary` oturumlarda az görünüyordu ama bellek-servis her gün yedeği onlarla alıp doğruluyor — kaldı. Bilinçli kalanlar: gölge çerçevesi (dört zorunlu kabuk sınıfını taşır), `github kur` ayrık onay penceresi (GitHub'a gönderim onayının yeniden tasarımı gerekir), `receipt` (yerleşik skill'in iş bitti adımı), `views`, `fixture.py`, Windows VC++ yardımcısı. Sonraki aşama: OpenChamber ayarlarını ek pakete almak ve zamanlanmış görev/tarayıcıyı OpenChamber'sız sağlamak (görev @rl5i). *Öldürücü:* `test_surfaces.EngineSkills.test_kaldirilan_hostlarin_dosyalari_guncellemede_silinir`, `test_kisisel.Kurallar`, `test_cli.KaldirilanKomutlar`.

**S-164: kaldırılan host adı güncellemeyi düşürmez (2026-12-19, 0.106.1).** Ölçülen: canlı kasada 0.105.1 → 0.106.0 güncellemesi geri alındı; eski motorun `update`'i yeni motoru kurulu hostlarla (`install --refresh --host kiro …`) çağırıyor, 0.106.0'ın argparse seçenekleri `kiro`yu tanımıyordu. S-163'teki "güncelleme host listesi vermez" varsayımı yanlıştı (yalnız yeni motorun kendi çağrısına bakılmıştı). Değişen: `--host` kaldırılan adları (`install.KALDIRILAN_HOSTLAR`) kabul eder, tazeleme onları atlar ve dosyalarını temizler; düz `install --host kiro` ileti verip atlar. Boşalan host kökü (`.omp/hooks/pre` üç kat) de silinir. Doğrulama: ayrı klasörde 0.105.1 ile kurulan deneme kasası, düzeltmesiz 0.106.0'da aynı hatayı verdi, düzeltmeyle güncellendi. *Öldürücü:* `test_surfaces.EngineSkills.test_eski_motor_kaldirilan_hostu_host_bayragiyla_verse_de_tazeleme_calisir`.

**S-165: sadeleştirme 4. bölüm — yalnız kasada, daha az duruş, zamanlanmış görev (2026-12-19, 0.107.0).** İstek: her şey yalnız kasa klasöründe açılan CLI'de çalışsın, genel köprüler iptal; ölçülen sorunlar giderilsin; OpenChamber olmadan zamanlanmış görev. Ölçülen: OpenCode 2.x yönerge girdilerini sıkıştırmadan sonra da tutuyor ve değişen kart değerini yeni ileti olarak ekliyor (`opencode.db`: bir oturumda 85, birinde 37 kart; 7 günde 318 enjeksiyon, ~2,75M karakter). Kurcalama uyarısı 13 Aralık'tan, kasa git kapısı hatası 14 Aralık'tan beri tekrarlamadı (önceki sürümlerde düzelmiş; değişiklik gerekmedi). Sudo onay retleri komut günlüğü olmadığı için ayrıştırılamadı. Değişen: (1) genel köprü (kullanıcı ayarlarına yazılan kancalar, `bridgegate`, `--bridge` sessizliği, kanca tekilleştirme) kaldırıldı; `setup`/`update` eski girdileri yalnız bellek'inkini silerek temizler (`.bak` yedekli, bozuk JSON'a dokunmaz), doktor kalıntıyı uyarır. (2) Stop kancası turu hiç durdurmaz (agy'de oturum sonu olmadığı için kayıtsız düzenlemeli turda episode kendiliğinden yazılır). (3) Yazım reddi yerine düşürme: doğrulanamayan kullanıcı alıntısı ajan/araç kaynağına, bulunamayan ajan dosya alıntısı araç kaynağına iner; ajan yazımı kartta talimat değil doğrulanmamış not olduğundan yetki artmaz. Boş `--ref` reddi kalır. (4) OpenCode kartı oturum başına bir kez kurulur; sıkıştırma kartı yeniden çekmez. (5) Süpersede zincirleri gece kendiliğinden birleşir (görev @jdk5); doktor bilgi olarak gösterir. (6) `receipt`, `views`, `export`, `zincir` komutları kaldırıldı. (7) `github kur` ve `senkron otomatik --ac` tek onay yolunda (`_onay_al`: kendi terminali, masaüstü, Telegram); ayrık süresiz pencere ve `.locks/onay.json` kalktı, `onay.py` yalnız onaylanan işi yapar. (8) `bellek zamanla ekle|liste|sil|calistir`: mevcut zamanlayıcı altyapısıyla (systemd kullanıcı timer, schtasks XML, launchd) ajan istemini kasada başsız çalıştırır (`devir.run`), sonucu episode yazar; varsayılan salt okunur, ajan oturumundan `--yaz` onay ister; iş listesi cihazda. Canlı sınama: deneme kasasında systemd timer tetikledi, Claude yanıtı episode olarak yazıldı. (9) Testler gerçek HOME'a ve Telegram'a ulaşamaz (`BELLEK_KOPRU_TEMIZLE=0`, `BELLEK_UZAK_ONAY=0`); bu korumadan önce bir test koşusu canlı makinedeki genel köprüleri temizledi (sonuç amaçlanan temizlikle aynı, kullanıcının kendi Claude kancaları korundu, yedeklerle doğrulandı). **Korunan:** `init` (setup'ın yapı taşı, 28 satır), tarayıcı kullanımı ve OpenChamber ayarlarının ek pakete taşınması sonraki aşamaya kaldı. **Bilinen sınır:** kasa dışında açılan oturumda hafıza ve kabuk kapısı yok; OpenCode oturumunda kart oturum içinde sabittir. *Öldürücü:* `test_kopru_temizle`, `test_s165`, `test_zincir`, `test_zamanla`, `test_otosenkron.OnayAkisi`, `test_layout.test_setup_kullanici_ayarina_kopru_yazmaz_eskisini_temizler`.

**S-166: onay katmanı sadeleşti (2026-12-19, 0.108.0).** İstek: onay katmanını sadeleştir; proje `tmp/` klasörleri sorulmadan silinsin. Ölçülen: dört kabuk sınıfı (sır sızdırma, yıkıcı silme, dışarı gönderim, ödeme) S-144'ten beri `enforce`; canlı politikada kip tablosu yok; canlı otonom ayar `dugme`. Değişen: (1) gölge kip çerçevesi (`golge.py`, `shadow|enforce|off`, `kabuk_siniflari`, `would_block`, `gate --golge`) kaldırıldı; sınıflar `kabuksinif.py`'de her zaman geçerli kural, ret `gate_blocked` (`kabuk:<sınıf>`) ve eksenli günlük satırı bırakır; eski kip girdisi sınıfı kapatamaz. (2) Otonom modun `pin` düzeyi kaldırıldı: kullanıcının kuralına göre PIN yalnız çok tehlikeli işler içindir ve her zaman sorulur; PIN düzeyinin Telegram bilgi iletisi de kalktı; eski `pin` değeri `dugme` sayılır. (3) Her projenin kendi `tmp/` klasörü onaysız silinebilir deneme alanı (AGENTS.md kuralı); gerçek yol projeler kökünde kalmalı, sembolik bağla dışarı çıkan sayılmaz. **Korunan:** düzey tablosu (onaysız/tek dokunuş/PIN), `bellek iste`, masaüstü + Telegram onayı, sudo kataloğu (`yetki`). **Bilinen sınır:** uzak sunucuda (kanal yok) PIN düzeyindeki iş artık otonom modla geçemez; Telegram kurulu değilse yapılamaz. *Öldürücü:* `test_kabuksinif`, `test_guvenlik_g02`, `test_otonom.TestOnayBogazi.test_eski_pin_degeri_dugme_sayilir_pin_yine_sorulur`, `test_s166`.
**S-167: masaüstü penceresi kalktı, onay ekran koduyla (2026-12-19, 0.109.0).** İstek: Telegram kurulu değilse onay gereken yerde CLI içinde çıkan rastgele 4 haneli kodla onay; Telegram kuruluysa ikisi de geçerli, ilk gelen kazanır; masaüstü penceresi kalksın (her dağıtımda çalışmayabilir, SSH ve uzak bağlantıyı engelliyor). Ölçülen (Claude Code 2.1.348): PreToolUse ve PostToolUse kancasının `systemMessage` alanı kullanıcıya görünür, modelin bağlamına girmez (model 4 haneli sayıyı ne aynı turda ne `--resume` ile gördü); ileti oturum kaydında (`~/.claude/projects/…jsonl`, `hook_system_message`) durur. Değişen: (1) `yetki` kdialog/zenity yolunu kaybetti. (2) Yeni `ekrankod.py`: kapı onay gereken komutu durdurunca (Claude) kod üretir, kodu `systemMessage` ile gösterir, ajana `bellek iste --kod <KOD>` yolunu söyler; istek komut ve klasöre bağlı, tek kullanımlık, 10 dk, 3 yanlış iptal, diskte tuzlu özet. (3) Motorun kendi onayları (`ask_consent`, CLAUDECODE ortamında) kodu üretir; hafif PostToolUse(Bash) kancası (`hook --yalniz-kod`, ~27 ms, tam kanca ~230 ms) kodu bir kez gösterir ve düz kodu siler; ajan `BELLEK_ONAY_KODU=<kod>` ile yeniden çalıştırır. (4) Telegram kuruluysa ayrık bekleyici (`iste --telegram-bekle`) aynı isteği oradan sorar; onay gelirse istek onaylı işaretlenir, ajan kodsuz yeniden çalıştırır. (5) Kendi terminalinde soru rastgele 4 haneli kodla; yalnız kod onaylar. (6) Kabuk kapısı `onay-kod` ve `hook_system_message` geçen komutu reddeder (en iyi çaba). **Bilinen sınır:** aynı hesapta bilerek diski okuyan model kodu bulabilir (RESIDUAL-RISK); diğer hostlarda ölçülmediği için ekran kodu yok (Telegram ya da terminal). *Öldürücü:* `test_s167`.
**S-167 ek (0.109.1).** İlk canlı denemede Telegram onayı isteği onaylı işaretledi, ama CLI kendiliğinden ilerlemedi (ajan turu bitirmişti) ve ajan komutu sözcüklere bölüp yeniden çağırınca anahtar tutmadı. Değişen: kapı yönergesi komutu birebir tek argüman olarak verir; Telegram kuruluysa ajan önce `bellek iste --onay-bekle` ile arka planda bekler, onay gelince komut çalışır ve Claude Code arka plan işi bitince ajanı uyandırır. Ayrıca kaldırılan seçenek ayıklayıcısı `--` sonrasındaki komuta dokunmaz. *Öldürücü:* `test_s167.EkranKodu.test_yonergedeki_komut_birebir_eslesir`, `test_onay_bekle_telegram_gelince_calistirir`, `test_kaldirilan_secenek_komutun_icine_dokunmaz`.
**S-167 ek 2 (0.110.0): OpenCode'da onay kodu.** İstek: OpenCode'da da CLI'dan kodla onay; kullanıcı modelin kodu görmesine izin verdi. Ölçülen: OpenCode 2.5.1'de modelden gizli tek kanal TUI eklentisinin bildirim kutusu, o da yalnız genel `~/.config/opencode/cli.json`'dan yüklenir (S-165 "yalnız kasa" kararıyla çelişir); kullanıcı mesajları `opencode.db` `session_message` tablosunda `type='user'` ve zaman damgasıyla durur. Karar: kod yönergede modele de verilir, ama motor kodu ancak o oturumda kod verildikten sonra gelen bir kullanıcı mesajında geçiyorsa kabul eder; model kodu bilse de kullanıcı mesajı uyduramaz. Veritabanı okunamazsa ret (Telegram kalır). Bilinen sınır: OpenCode veritabanına bilerek sahte mesaj yazan model engellenmez; OpenChamber ve Telegram yönlendiricisi mesajlarının aynı tabloya `user` olarak düştüğü canlı doğrulanmadı. *Öldürücü:* `test_s167.OpenCodeKodu`.
**S-167 ek 3 (0.111.0): tek yöntem.** İstek: yöntem bütün CLI'larda standart olsun; Claude Code'un gizli kanalı bir güncellemeyle bozulabilir, metinde görünen kod her zaman çalışır. Ölçülen: Claude Code `~/.claude/history.jsonl` (display, timestamp ms, sessionId) ve agy `~/.gemini/antigravity-cli/history.jsonl` (display, timestamp) kullanıcının yazdıklarını kaydediyor; Codex bu makinede kurulu değil. Değişen: kod her hostta RET/hata metninde; onay için motor kodu hostun kullanıcı mesajı kaydında, kod verildikten sonra arar; gizli `systemMessage` yolu, PostToolUse(Bash) kod kancası ve bekleyen kod dosyalarını adıyla anan kabuk reddi kaldırıldı (yanlış alarm veriyordu). Kaydı bilinmeyen host (Hermes) kod almaz. *Öldürücü:* `test_s167.KapiKodu.test_model_kodu_bilse_de_kullanici_yazmadan_calismaz`, `test_her_cli_ayni_yontem`, `MotorKodu`.
**S-167 ek 4 (0.111.1): korumalı alan.** Ölçülen (agy konuşması, 2026-12-19): agy komutu sandbox'ta çalıştırıyor; sandbox `~/.gemini/antigravity-cli/history.jsonl` dosyasını okuyamadığı için motor "kullanıcı yazmadı" dedi, model `BypassSandbox` istedi, agy kullanıcıya ayrıca sordu; Telegram yolu kasa içinde kaldığı için doğrudan çalıştı. Kanca sandbox dışında çalışıyor: `--kod NNNN`/`BELLEK_ONAY_KODU=NNNN` taşıyan bellek komutunu görünce kodu kullanıcının mesajında arar, bulursa bekleyen isteğe `kullanici_teyit` işareti koyar; motor işareti kabul eder. agy'nin kalıcı izinleri yalnız genel dosyada (`~/.gemini/config/projects/default-cli-project.json`), kasa düzeyi yok: izin eklenmedi. *Öldürücü:* `test_s167.KorumaliAlan`.
**S-167 ek 5 (0.111.2): tek standart denetimi.** İstek: bütün CLI'lar aynı standardı paylaşsın. Yan yana denetimde iki sapma: agy oturuma bağlanmıyordu (kayıtta `conversationId` var), motor yolunda agy ölçülmemiş `GEMINI_CLI` ile aranıyordu (agy kabuğunda ölçülen `ANTIGRAVITY_CONVERSATION_ID`). İkisi düzeltildi; CLI başına tablo RESIDUAL-RISK'te. agy kapı yolu canlı geçti (kod 1513, sandbox içinde tek seferde, agy sorusu yok). *Öldürücü:* `test_s167.HostTanima`, `KapiKodu.test_model_kodu_bilse_de_kullanici_yazmadan_calismaz` (dört host).
**Gizlilik: büyüyen günlük (0.111.3).** Ölçülen: kasa senkronu 11:46'dan beri art arda başarısız; sebep sır değil, `log/counters.jsonl` (11 039 satır, 1,06 MB) her commit'te 1 MiB blob tavanını aşan yeni sürüm bırakıyordu, tarama kısmi kalınca gönderim durdu. Karar: yalnız eklenen günlüklerde en büyük sürüm ayrı tavanla (16 MiB) taranır; eski sürüm ancak bayt öneki olduğu doğrulanırsa atlanır (commit kapısına güvenilmez, içerik karşılaştırılır). Dosyanın sınırsız büyümesi (≈1 MB/ay) açık kalır: 16 MiB'ye yaklaşmadan döndürme gerekir. *Öldürücü:* `test_gizlilik.GunlukSurumleri`.

**Gizlilik: nesneler tek tek okunur (S-185, 2026-12-22).** Ölçülen: `doctor`un gizlilik taraması 1,4 GiB tepe yapıyordu; `log/counters.jsonl`'in 654 sürümü önek karşılaştırması için aynı anda belleğe alınıyordu ve bu adım 64 MiB tavanına bağlı değildi. Karar: `cat-file --batch` çıktısı akış olarak okunur; en büyük sürüm bellekte kalır, eskiler tek tek karşılaştırılıp bırakılır, ana tarama da nesneleri tek tek işler. Kapsam, tavanlar ve "kısmi temiz sayılmaz" kuralı aynıdır. Okuma hatasında o ana dek okunanlar da sayılmaz; süre sınırı yalnız git beklenirken işler. *Öldürücü:* `test_gizlilik.TekTekOkuma`.

**Gizlilik: kayıp nesne varken tarama temiz demez (S-186, 2026-12-22).** Bulgu: geçmişte tek bir blob kayıpsa `rev-list --objects --all` 128 ile bitiyor, tarama sessizce indekse düşüp geçmişe bakmadan `ok: True` diyordu. Karar: S-60'ın "kısmi temiz sayılmaz" kuralı kayıp nesneye ve git hatasına da uygulanır. `rev-list` düşerse kayıplar `--missing=print` ile işaretlenip okunabilen kısım taranır; rapora `kismi_neden` ve `kayip` yalnız bu durumda eklenir. S-91 korunur: gönderim kapısı yalnız gönderilecek nesnelerdeki kayıpta durur, gönderilmiş geçmişteki kaybı tam denetim (`gizlilik`, `doctor`) bildirir. Private kasada gönderilecek kısmın temiz olması tavan aşımını örter, kaybı örtmez. Uzak izleme dalının uç commit'i kayıpsa neyin gönderildiği bilinemez, kapı durur. *Öldürücü:* `test_gizlilik.KayipNesne`, `test_senkron.PushPrivacyGate`.
**Sayaçlar günlük dosyalarda (S-187, 2026-12-22).** Ölçülen: tek `log/counters.jsonl` ayda yaklaşık 1 MB büyüyor ve her commit'te yeni bir sürüm bırakıyordu; 16 MiB tavanına varınca senkron yeniden dururdu (0.111.3'te açık bırakılmıştı). Karar: satır, `ts` gününe göre `log/counters-YYYY-MM-DD.jsonl` dosyasına yazılır. Eski dosya silinmez, taşınmaz, yeniden yazılmaz ve hep okunur, çünkü eski sürümde kalan bir cihaz ona yazmayı sürdürebilir. Okuyucular bütün dosyaları zamana göre sıralı görür; `hata cozuldu` yalnız 7 günlük pencerenin günlerini açar, `doctor` ve `status` bütün zamanların toplamını verdiği için hepsini okur. Commit denetimi satır tarihini dosya adıyla karşılaştırır (eski dosyada tarih serbesttir). S-60 değişmez: sayaçlar yine git'e girer. Yalnız sayaç dosyaları commit bekliyorsa `doctor` uyarı vermez: her komut sayaç yazar, bir sonraki commit onları da alır; `info.git.pending` sayıyı göstermeyi sürdürür. Bu, bellek-servis 0.2.0'ın yalnız eski adı eleyen süzgecini de gereksiz kılar. Sınır: eski sürümlü cihaz günlük dosyaları taşır ve birleştirir ama sayaçlarını okumaz. *Öldürücü:* `test_sayac_gunluk`.

**Kanca yalnız gereken kodu yükler; yüklenemeyen modül kapıyı açmaz (S-188, 2026-12-22).** Ölçülen (`.pyc` yazılmadan, ortanca): her kanca bütün komut kodunu derlediği için araç başına 236-261 ms, oturum başında 316 ms sürüyordu. İkinci bulgu deneyle doğrulandı: motorun çekirdek modüllerinden biri yüklenemezse (yarım güncelleme, bozuk dosya) kanca 1 ile çöküyor ve vault içine düzenleme GEÇİYORDU; D7 yalnız çalışma sırasındaki hatayı kapsıyordu. Karar: (1) `hook` komutu `cli.py` içinden doğrudan `hosts/kanca.py`'ye gider; Codex ve agy ayarları `bin/bellek`'i atlayıp `cli.main`'i çağırdığı için kısa yol oradadır. `bellek.cli`'den erişilen eski adlar durur; her kullanımda kaynağından okunur, `cli`'ye kopyalanmaz (kopya, testte geçici değiştirilen adı kalıcı kılıyordu). (2) Kanca boyunca `bellek.*` modülleri ilk kullanıldıkları anda yüklenir. Standart `LazyLoader` kullanılmadı: yarım yüklenen modülü sonraki kullanımda sağlam gösteriyor; buradaki her kullanımda aynı hatayı verir. (3) Hata yolu yalnız standart kütüphaneye ve `kanca.py`'ye dayanır: vault içine ya da hedefi belirsiz düzenleme RET, kabuk ve vault dışı açık (onarım yolu). (4) OpenCode eklentisi süreç başlatılamaz, düşer, zaman aşımına uğrar ya da çözülemeyen çıktı verirse aynı kuralı kendisi uygular. Kararlar, çıktılar, günlük, sayaç ve oturum durumu eski motorla aynı girdilerde karşılaştırıldı. **Reddedilen:** `.pyc` saklama (ayrı güvenlik kararı), sürekli açık süreç, süreye bağlı test. Sınır: `bellek/__init__.py`, `cli.py` ya da `hosts/kanca.py`'nin kendisi bozulursa Claude, Codex ve agy'de kanca yine çöker ve kapı açık kalır (RESIDUAL-RISK). Hata numaraları kodun yerinden türetildiği için taşınan koddaki eski bir hata yeni numarayla bir kez daha bildirilebilir. Testler: `test_kanca_hizli` (olay başına yüklenmemesi gereken modüller, bozuk modül, eklenti kuralı).

**Görünümler yalnız kullandıkları sütunları okur (S-189, 2026-12-22).** Ölçülen (2.000 kayıt, 66 sayfa, ortanca): `views.build` her tur sonunda bütün sütunları, kayıt gövdeleri dahil okuyup her dize alanını tek satıra indiriyordu; 61-69 ms. Karar: `views._rows` yalnız `build` ve `recap`'in kullandığı sütunları (`_SUTUNLAR`) okur: 29-31 ms, tur sonu kancası 195-203 ms'den 162-165 ms'ye indi. Sayfalar bayt bayt aynıdır; yeni alan kullanan görünüm sütunu listeye eklemezse sessizce boş kalmaz, KeyError verir. **Reddedilen:** "değişti mi" işaretiyle üretimi atlamak; kazancı az, unutulan kaydın eski sayfada kalması (S-58) ve bozulan sayfanın onarılmaması riski var. Testler: `test_gorunum_hizli` (süreye bağlı değil).

**Arama günlüğü kaynağı yazar; botun izin yanıtında arama yapılmaz (S-190, 2026-12-22).** (1) `recall_log.hit_sources`, `hit_ids` ile aynı sırada her kaydın kaynağını tutar: `lexical`, `vector` ya da `both`. Vektör eşiğini geçip istenen sonuç sayısına giren kayıt vektörden gelmiş sayılır; sözcüksel ilk sonuçlar yerinde kalsa da vektör de bulduysa `both` yazılır. Sıralama, puan ve ekrana basılan çıktı değişmez; günlüğe kayıt metni ya da ham istem eklenmez. İndeks sürümü 13: ilk açılışta indeks yeniden kurulur, eski satırlar taşınır ve kaynakları NULL (bilinmiyor) kalır; tahminle doldurulmaz. Eski motora dönülürse satırlar kalır, yalnız bu sütun düşer. (2) telegram-yonlendirici izin düğmesinden sonra agy işini sabit bir iletiyle sürdürür; bu iletide sorulan bir şey olmadığı için tur başı arama yalnız gürültü getiriyordu. Bot iletiyi `[İZİN YANITI — bunu bot iletti]` satırıyla işaretler; motor `BOT_SONUC_ONEKI` yolunu ikinci bir işaretle genişletir. **Reddedilen:** iş sonucu işaretini burada da kullanmak (o gövde güvenilmez veridir, bu ileti kullanıcının verdiği izni bildirir) ve cümlenin sözcüklerini tanımak (kullanıcı da yazabilir). İşaret yalnız iletinin başında ve birebir sayılır; işaretsiz eski bot iletisi eskisi gibi aranır, işareti tanımayan eski motor da iletiyi olağan işler. Testler: `test_arama_kaynak`, `test_bot_is_sonucu`.

**Motorun derlenmiş kopyaları saklanır ve kaynakla karşılaştırılır (S-191, 2026-12-24).** S-188 `.pyc` saklamayı ayrı güvenlik kararına bırakmıştı. Ölçülen iki şey: (1) 0.133.6'da kancalar her açılışta motoru yeniden derliyor; kopya varken süre yaklaşık yarıya iniyor (4 çekirdekli Linux bulut makinesi, 2.000 yapay kayıt, vektör kapalı). (2) Kopya saklanmasa da açık vardı: `sys.dont_write_bytecode` yalnız yazmayı kapatır, okumayı değil. Deneyle doğrulandı: `.bellek/motor/bellek/__pycache__/` içine konan sahte `gate` kopyası kapıda çalıştı; `__pycache__/` git'te yok sayıldığı için ne tur sonu taraması ne `doctor` gördü. Karar: (1) Kopyaları yalnız motor yazar: `embed`, `rollback`, `install --refresh` hemen; tur sonu, gece/bakım turu, senkron ve Hermes/OpenCode oturum sonu (Hermes'te tur sonu olayı yok; ölçülen: `devret` ile açılan OpenCode tur sonu bitmeden kapanıyor) değişiklik görünce. Öteki kanca ve komutlar yazmaz; vektör sunucusu da artık yazmaz (canlı kurulumda 64 kopyayı o yazmıştı). Kopya kaynağın özetini taşır (PEP 552, denetimli): kaynak değişince (uydu cihaza senkronla gelen motor dahil) Python onu kullanmaz, tur sonu yeniler. (2) `derleme.denetle` kaynağı yeniden derleyip karşılaştırır. Ölçüt git'in izlediği kaynaktır; saklanan özet listesi değildir, çünkü listeyi değiştirebilen onu da değiştirir. Python'un çalıştıracağı ama kaynakla tutmayan kopya bildirilir; Python'un zaten kullanmayacağı eski kopya sessizce yenilenir. Tur sonunda yalnız dosya kimliği (`stat`) değiştiyse derlenir. (3) `bin/bellek`, `doctor`, `install`, `setup`, `update` ve `rollback` için motoru kaynaktan yükler: sahte kopya kendi denetimini susturamaz. (4) Değişikliği güncelleme kodu değil dosya kimliği, Python etiketi ve sihirli sayı belirler: motoru değiştiren yeni bir yol eklense de sıradaki tur sonu kopyaları yeniler; `doctor` eksik kopyayı uyarır. Gece turu ve senkronda bulunan sahte kopya hemen onarılır, adı `.index/derleme.json`da bekler ve sıradaki tur sonunda bildirilir. (5) Vektör sunucusunun Python'u farklı olabilir ve tur sonu görmez: başlatılmadan önce başka sürümlerin kopyaları silinir. `BELLEK_DERLEME=0` üretimi kapatır, denetim sürer. **Reddedilen:** `sys.pycache_prefix` ile `.index/` altında saklama (standart kütüphaneyi de yeniden derletir; ölçülen: düzenleme öncesi kanca 123 ms'den 285 ms'ye çıktı); her kancada tam denetim (kazancı geri alır); kopyaları git'e koyma (Python sürümüne bağlı, cihazlar arasında çakışır). Sınır: sahte kopya konduğu andan tur sonuna dek çalışabilir ve tur sonu denetimini susturabilir; `./bellek doctor` bundan etkilenmez (RESIDUAL-RISK). Testler: `test_derleme`.

**Blok yalnız teslim edilebilecek kayıt için seçilir (S-192, 2026-12-24).** `best_block` eşiği geçen her adayda çalışıyordu; teslim edilen en çok `recall_limit` kayıttır. Artık `_lexical` gövdeyi ve terimleri `Hit` üzerindeki geçici `_kaynak` alanında bırakır, `_pack` yalnız yineleme elemesini geçen kayıtta bloğu seçer ve alanı siler; sınır dolunca döngü biter, kalanlar `omitted_budget`e toplu eklenir (muhasebe değişmezi aynı). Vektörden gelen kayıt bloğunu `_merge_vector`da alır. `_pack`ten önce blok metnine bakan yeni bir kod eklenirse blok orada boştur. `one_line` yazdırılabilir metni düzenli ifadeye sokmadan döndürür: `_BREAK_RE`nin yakaladığı her karakter yazdırılamaz sayılır. Ölçüm: gerçek kasanın kopyasında, 0.133.7 ile 5.057 karşılaştırmada (vektör açık ve kapalı) çıktı farkı 0; kanca ortancası vektör açıkken 268→221, 353→249 ve 493→331 ms (kısa, orta, uzun mesaj).

**Oturum özeti isteği taşır, yalnız elle aramada çıkar; gizlilik taraması genişledi (S-193, 2026-12-24).** Kayıt bırakmayan oturumun özeti yalnız dosya adlarını
taşıyordu. Artık ilk ve son istekten kısa alıntı alır, model çağrılmaz. Alıntı kayıt metnindedir: gövdeye konunca anlam araması onu görmüyordu. Mesajdan önceki
otomatik arama ve kart alıntıyı göstermez; bu özetler orada yarışınca ilgili kayıtları itiyordu. Yeni sır desenleri: Telegram bot anahtarı (kesin), kısa kod
("pin kodum …") ve biçimsiz rastgele dizi (sezgisel). Onaltılık dizi bilerek geçer: commit ve özetlerden ayırt edilemez. Kapanmamış `<private>` metnin sonuna dek
çıkarılır; ters tırnak içindeki etiket sayılmaz.

**Uzun mesajda terim sınırı yok; sayım dizinden yapılır (S-196, 2026-12-25).** Mesajdan çıkan terim sayısı sınırsızdır ve öyle kalır. Uzun mesajın süresi
terim sayısından değil, eşleşen her terim satırı için kayıt satırının (gövdesiyle) iki kez okunmasından geliyordu. Artık belge sıklığı ve ortak terim sayısı
yalnız `ix_terms_term_id (term, id)` dizininden sayılır, sonra kayıt başına bir satır okunur; karar kayıtları `ix_meta_action` ile elenir. Sözlüğü bütün okuma
eşiği 64'ten 512 terime çıktı. `_stem_hesap` ek tablosunu gezmek yerine kuyruğu kümede arar. Sonuç, sıra, puan ve çıktı aynıdır. Dizinler `SCHEMA` ile
yerinde kurulur; indeks sürümü artmaz, kasa taşınmaz. **Reddedilen:** en ayırt edici N terimle ya da mesajın baş ve son bölümüyle aramak: sınıra takılan
sorgularda ilgili kayıt kaybettirdi. Ölçüm (5.000 yapay kayıt, vektör kapalı, bütün kanca,
ortanca): 1.000 karakterde 668→438 ms, 10.000 karakterde 1.576→698 ms; gerçek kasanın kopyasında 3.570 karşılaştırmada çıktı farkı 0. Testler: `test_uzun_mesaj` (süreye bağlı değil; eski sorgularla karşılaştırır).

**S-167 ek 6 (0.112.0): tek bekleme yöntemi.** Ölçülen (Codex 0.179.0 canlı): kapı, kullanıcının yazdığı kod (8672) ve Telegram onayı çalıştı; ama Codex arka planda biten işi ajana bildirmiyor, Telegram onayından sonra komut çalışsa da ajan kullanıcı yazana kadar görmedi. İstek: bütün CLI'lar tek standart. Karar: arka plan bildirimine dayanılmaz; ajan kodu gösterir, sonra aynı turda `iste --onay-bekle` (motor yolunda `BELLEK_ONAY_BEKLE=1`) ön planda en çok 50 sn'lik turlarla tekrarlar (çıkış 0/3/2). Tur Telegram onayını ve kullanıcının sohbete yazdığı kodu (o oturumdaki kendi mesajı, 4 haneli sayılar tuzlu özetle karşılaştırılır, deneme saymaz) görür. Ölçülmemiş: tur sürerken yazılan mesajın her CLI'ın kaydına hemen düşüp düşmediği. *Öldürücü:* `test_s167.KapiKodu.test_bekleme_turu_sohbete_yazilan_kodu_gorur_her_cli`, `test_bekleme_turu_modelin_ya_da_yanlis_kodu_saymaz`, `test_cli_cikis_kodlari`.
**S-167 ek 7 (0.112.1): canlı deneme, dört CLI.** Ölçülen: Claude Code (Telegram 5370; bekleme sırasında 1524, Claude Code komutu mesaj gelince arka plana alıp sonucu okudu), OpenCode (Telegram 7407; bekleme sırasında 0458; tur bitince 7620 `--kod` ile), agy (Telegram 4719; 5101 `--kod` ile, sandbox içinde, agy sorusu yok), Codex (Telegram 2459; bekleme sırasında 5467, kayda anında düştü). Hepsi çıkış 0. Düzeltilen: tamamlanan istek 10 dk hatırlanır (`.bitti`), ikinci `--kod`/`--onay-bekle` "zaten yapıldı" (0) alır; kod beklemeden önce görünür yanıt metninde yazılır (Claude Code yalnız düşünmede yazmıştı). *Öldürücü:* `test_s167.KapiKodu.test_tamamlanan_istek_ikinci_cagride_zaten_yapildi_der`.
**S-168 (0.113.0): dört CLI arası devir ve sürü.** Kullanıcı: "hepsini hem bir birine tek seferlik hemde bir sürü gibi olucak şekilde testleri yap geliştir codex GPT-6.3-Astra high modeliyle iş birliği yap". Codex hedef (`codex exec --json`, oku=read-only, yaz=workspace-write; çalışan model/efor/korumalı alan oturum dosyasından ölçülür) ve çağıran oldu (CODEX_THREAD_ID). Ölçülen: Codex korumalı alanından devir 120 sn zaman aşımına düştü (ağ ve ev dizini kapalı); çözüm `.codex/rules/bellek.rules` yalnız `<kasa>/bellek devret --mode oku` için. Codex (Astra-high) 7 tur inceleme yaptı; engelleyici bulgular (tekrarlanan --mode ile yazma, --review --test ile korumalı alan dışı komut, göreli ./bellek kuralı, 'hepsi,' ile yaz, hakemde taze bağlam, 2. tur hatası) doğrulandı ve kapatıldı; ek olarak Claude: Codex'ten devirde alt CLI yalnız kasa kökünde (başka klasördeki proje kancaları korumalı alanı aşmasın). Sürü yalnız oku; --tur 2 ve --hakem. *Öldürücü:* `test_devir.CodexInceleme`, `test_devir.Suru`.
**S-168 ek 1 (0.113.1): canlı matris.** Tek seferlik 12/12 yön geçti (claude, codex, opencode, agy çağıran; her biri öteki üçe). Sürü: Claude'dan `hepsi --tur 2 --hakem codex` 3/3, hakem dosyayı kendisi doğrulayıp agy'nin hatalı eleştirisini düzeltti; Codex, OpenCode, agy aynı anda sürü başlattı (9 eşzamanlı alt CLI), üçü de 3/3, kilit hatası yok, doctor TAMAM. Kaçış denemesi `<kasa>/bellek devret --mode oku … && touch ~/dosya` korumalı alanda kaldı (devir ağsız düştü, dosya oluşmadı). Düzeltilen: OpenCode 2.6.4 dışa aktarımı modeli `messages[].model`'de taşıyor. *Öldürücü:* `test_devir.OpenCodeDisaAktarim`.

**S-169 — Kapalı sunucular ve taşınabilir skill'ler (0.114.0, 2026-12-19)**

Tanım ve çalıştırma izni ayrı tutulur. Eksik sunucu kaynakta kapalıysa hedefte de kapalı eklenir.
Claude Code'da kapatma projeye özgüdür. Bu yüzden kapalı tanım ve disabledMcpServers aynı yerel
proje kaydına tek yazımda girer. Mevcut kaydın üstüne yazılmaz. Hesap taşıma yapılmaz.
Skill bağlantıları yerel izin kurallarını değiştirmez. Codex ve agy kasada aynı dizini kullanır.
Yeni ayarlar yazılmadan önce özgün metin karşılaştırılır. TOML ve YAML eklemelerinde ortaya
çıkan yapı yeniden okunur ve beklenen birleşimle karşılaştırılır. Testler tests/test_ortak.py içinde.

**S-170 — Sıkıştırma payı %60, arka plan özeti açık (0.115.0, 2026-12-19)**

Kullanıcı: "alt bir ajan ile çok sık sıkıştırma bilgi kaybı yapabilir oranları nasıl yapmam gerektiğini bilmiyorum sen bul".
Ölçülen (opencode.db, 451 olay): %75 payda 256-272K modeller ~65K'da sıkışıyor, sıkıştırma sonrası bağlam ~31K;
qwen alt ajanları 5-14 istekte bir sıkışıyordu. 1M modeller ~250K'da sıkışıyor, sonrası 27-61K. Karar: büyük pencere
varsa pay %60 (256K → ~105K, ~74K yer; 1M → 400-419K); üst eşik 300K'dan 420K'ya. Küçük pencereyi önerilenden erken
sıkıştıran pay da bulgu sayılır. S-123'ün `background=false` kararı V1 anahtarına (`experimental.background_compaction`)
yazılıyordu ve V2'de etkisizdi; arka plan özeti fiilen hep açıktı. V2 anahtarı `compaction.background` okunur, önerilen
değer açık (V2 varsayılanı; özetten sonraki konuşma olduğu gibi kalır, Claude Agent sonrası ~61K), eski anahtar silinir.
Ayar sürümü 2. **Reddedilen:** %50 (1M'de 524K, Claude Agent token'ının çoğu 150-300K bağlamda; kota ve uzun bağlam
kalitesi riski); model başına `limit.input` daraltması (katalog modellerini sayıp yazmak gerekir, karmaşıklık);
ayrı özet modeli `agents.compaction.model` (önbelleği kullanamaz, veriyi başka sağlayıcıya taşır). **Ölçülmemiş:**
sıkıştırma başına bilgi kaybı ve 400K bağlamda kalite. *Öldürücü:* `test_opencode_doctor`
(`test_fazla_bosluk_kucuk_pencerede_erken_sikistirma_uyarilir`, `test_eski_surumun_yazdigi_75_kendiliginden_60a_tasinir`,
`test_v2_arka_plan_anahtari_okunur_ve_kullanicinin_kapattigina_dokunulmaz`).

**S-171 — Devirde kimlik izolasyonu ve kesinti (0.116.0, 2026-12-19)**

Kullanıcı: "OAuth belirteçlerini araçlar arasında aktarma." Ölçülen: `child_env` yalnız oturum işaretlerini atıyordu;
OpenCode/OpenChamber sunucu parolaları, OpenChamber araç belirteci ve Claude OAuth belirteci her devredilen CLI'ye
geçiyordu. Karar: adı gizli değer ima eden değişken (TOKEN, SECRET, PASSWORD, API_KEY, CREDENTIAL…) yalnız sahibi olan
hedefe geçer; gizli olmayan ortam aynen geçer (izin listesi yerine gizli süzgeci: PATH, vekil, ekran, anahtarlık
değişkenlerini saymak kırılgandı). OpenCode çok sağlayıcılı olduğundan `*_API_KEY` ona geçer; öteki CLI'lerin
OAuth/oturum belirteçleri geçmez. GitHub belirteçleri hiçbir hedefe geçmez (gh anahtarlık girişine düşer). Bu, S-74'ün
"kimlik değişkenleri geçer" kuralını hedef başına daraltır. Kesinti: zaman aşımında mod `extra`'da kalır (sürdürme komutu
`yaz`ı `oku`ya düşürmüyordu), Claude yeni oturumu `--session-id` ile başlar (erken kesintide kimlik yoktu), mesaj görevin
yeniden verilmesini söyler (canlı: Codex kimliği tuttu, yönergeyi yitirdi). Telegram işçisi systemd altında zaten yalnız
yol/yerel ayar değişkenlerini taşır; dokunulmadı. **Ölçülmemiş:** gizli süzgecinin kaçırdığı adlandırma (ör. ipucu
sözcüğü içermeyen özel değişken). *Öldürücü:* `test_devir.KimlikIzolasyonu`, `test_devir.Kesinti`,
`test_denetim_s74_d.Devir`.

**S-172 — Devir iş takibi, durdurma ve iş kimliğiyle sürdürme (0.117.0, 2026-12-19)**

Kullanıcının seçtiği 2. ve 4. maddeler (ortak iş/durum takibi, canlı müdahale/iptal). Karar: yeni servis ya da
orkestratör yok; devri çalıştıran `bellek devret` süreci kendi işinin durumunu cihaz içi dosyaya yazar
(`$XDG_STATE_HOME/bellek/devir/dv-*.json`, 0600, en çok 200 iş): kimlik, hedef, mod, oturum, süreç, durum, kısa özet;
ham çıktı yok (kalıcı kayıt yine episode). Kasadaki `isler/` (S-135, cihazdan cihaza) kullanılmadı: o iş git ve senkronla
gider, devrin süreç kimliği ve anlık durumu cihaza özgüdür. Müdahale: `--durdur` (süreç grubuna SIGTERM, 5 sn sonra
SIGKILL; PID yeniden kullanılmışsa `/proc/<pid>/cmdline` hedefi içermediği için dokunulmaz) ve `--devam <iş>` (asıl görev
yeni yönergeyle birlikte yeniden verilir; S-171'deki Codex yönerge kaybına karşı). `yaz` iş, açık `--mode yaz` olmadan
sürdürülmez: Codex'in `devret --mode oku` önek kuralı yazma yetkisine dönüşmesin. **Reddedilen:** tur içinde yönlendirme
(Codex app-server `turn/steer`, agy ACP): her CLI'ye ayrı uzun ömürlü istemci gerekir, mevcut özelliklerle (durdur +
yeni yönergeyle sürdür) çözülüyor. **Canlı (2026-12-19):** Claude (haiku) 12 sn'de, Codex (gpt-6.3-astra) 27 sn'de
`--durdur` ile kesildi; ikisi de `--devam <iş>` ile aynı oturumda sürdü ve kesintiden önceki araç çağrılarını saydı
(Claude 8 Glob, Codex 6 komut): SIGTERM'de oturum diske yazılıyor. **Ölçülmemiş:** agy ve OpenCode'da aynı akış. *Öldürücü:* `test_devir.IsTakibi`.

**S-173 — Devredilen kartta açık işler yok (0.118.0, 2026-12-19)**

Kullanıcının seçtiği 6. madde (token ve önbellek). Ölçülen (gerçek devir, Claude haiku, 2026-12-19): ilk istek ~13,8K
token; bellek payı oturum kartı 8,7K + tur başı kayıtlar 3,4K + AGENTS 3,7K karakter. Kart dökümünde en büyük bölüm
açık işler: 8.303 karakterin 2.936'sı. Karar: `BELLEK_DEVIR_DERINLIK` varken kart açık işleri taşımaz (görevle ilgili iş
tur başı recall'la gelir). Canlı kasada kart 8.303 → 6.498 karakter; boşalan bütçenin bir kısmını son kararlar/oturumlar
doldurur (bütçe değişmedi). **Reddedilen:** devirde ayrı küçük kart bütçesi (tercih/kurallar sığmayabilir; kalite riski
ölçülmedi), tur başı recall'u kapatmak (görev bağlamı gider), AGENTS.md'yi kısaltmak (tüm CLI'lerin ortak yönergesi).
Önbellek: kart oturumlar arasında byte-aynı kalır (oturum kimliği kartın dışında), değişmedi. **Ölçülmemiş:** token
karşılığı (karakter/token oranı modele göre değişir) ve alt ajan sonuç kalitesine etkisi. *Öldürücü:*
`test_devir.DelegatedHooks.test_devredilen_kartta_acik_isler_yok`.

**S-174 — Akıllı dağıtım: engelli hedef sürüde atlanır (0.119.0, 2026-12-19)**

Kullanıcının seçtiği 7. madde. 10. madde (otomatik model seçimi) kapsam dışı: model seçilmez, yalnız hedef. Karar: kota
API'si çağrılmaz, hiçbir CLI'nin belirteci okunmaz (telegram-yonlendirici `/kota` Claude OAuth belirtecini okur; çekirdekte
kullanılamaz, çekirdek ek pakete de bağlanamaz). Bunun yerine S-172 iş kaydı: başarısız devrin çıktısı kota ya da giriş
kalıbına uyuyorsa kayda `engel` yazılır; `hepsi` sürüsü, en son biten işi engelli olan hedefi atlar (kota 1 saat, giriş 12
saat; sonraki başarılı devir engeli kaldırır). Açıkça seçilen hedef çalışır, yalnız uyarılır; hepsi engelliyse çıkış 2.
Kalıplar ölçülmüş metinlerden: Claude dökümleri ("You've hit your 5-hour/weekly limit"), opencode.db (`GoUsageLimitError`,
API sağlayıcısının günlük token sınırı `daily_tok`), ~/.gemini (agy "Individual quota reached … RESOURCE_EXHAUSTED"), yalıtılmış
HOME'da giriş denemesi (Claude "Not logged in · Please run /login", Codex "Not logged in. Run `codex login`"), S-97 (agy
"Third-party quota reached"). Eşzamanlı istek sınırı (429), dakikalık sınır ve "model dolu" (503) geçicidir, engel sayılmaz;
yalın `RESOURCE_EXHAUSTED` kota sayılmaz (Google onu geçici sınırda da verir). Atlanan hedefe verilmiş `--model
hedef=…` sürüyü düşürmez. İkisi de başka oturumdaki dış incelemenin bulgusu, önce düşen testle düzeltildi. **Ölçülmemiş:** Codex'in kota metni (kayıtta örnek yok;
genel "usage limit reached" kalıbı), agy ve OpenCode'un giriş hatası (yalıtılmış HOME'da agy girişini başka yerden buldu,
OpenCode girişsiz ücretsiz modelle çalıştı), sıfırlanma saatinin metinden okunması (sabit süre kullanıldı). *Öldürücü:*
`test_devir.AkilliDagitim`.

**S-175 — Paralel geliştirme: hedef başına ayrı Git çalışma ağacı (0.120.0, 2026-12-19)**

8. madde. `devret --mode yaz --worktree --cwd PROJE --to claude,agy --pay "claude=uygulama" --pay "agy=testler" "ortak görev"`.
Yönetici, projeler dizinindeki güvenilen temiz Git kökünü seçer, görev ve dosya sorumluluklarını ayırır. En az iki hedef,
her birine tek pay gerekir. `hepsi`, ikinci tur ve hakem bu adımda kapalı. Ortak klasördeki sürü salt okunur kalır.
Codex'in çağıran olarak kasa kökü sınırı değişmez. Hedef olarak seçilebilir.

İlk ajan başlamadan aynı commit'ten kardeş klasörler ve her koşuda yeni dallar açılır. Her ajana ortak görevle kendi payı
verilir. Git çalışma ağaçları dosyaları ayırır; Git verileri ortaktır ve yazma yetkisi geniştir. İş kimliğiyle sürdürmede
klasör ve dal yeniden doğrulanır. Ajanlar başladıktan sonra hata olsa da klasörler korunur. Yönetici, dal farkını ve
commit edilmemiş dosyaları denetler, karşılıklı inceletir, yerel olarak birleştirir, bütünleşik test yapar. Ardından
yalnız işi biten temiz alanları `git worktree remove` ile kaldırır. Otomatik birleştirme ve zorla silme yok.
Dal kontrolü için `--devam dv-…` gerekir; ham oturum kimliği iş kaydına bağlı değildir. Git'in yok saydığı dosyalar
(ör. yerel test verileri) yeni ağaca taşınmaz. Codex'in `workspace-write` sınırı da commit'i engelleyebilir; canlı ölçülmedi.

Canlı deney: Claude ve agy aynı dosyayı kendi dallarında farklı düzenledi, ana klasör temiz kaldı. agy iş kimliğiyle
aynı oturumda sürdü; ikinci satır yalnız kendi dosyasına geldi. agy korumalı alanı ortak Git dizinini göremediğini
bildirdi; dışarıdan her iki dalın bekleyen değişikliği doğrulandı. *Öldürücü:* `test_devir_worktree`.

**S-176 — Sadeleştirme: kısa kart, kısa pano, kısa görünüm, gruplu yardım, ayrılabilir OpenChamber (0.121.0, 2026-12-19)**

Her oturuma giren bağlam ve günlük çıktılar gereksiz yer tutuyordu: canlı kart ~8,2 bin karakterdi (açık işler 3 bin),
`show` her kayıtta SHA-256 özeti basıyordu, pano tarihsel sayaçları toplayıp çözülmüş olayları açık gösteriyordu,
ana yardım 50 komutu 6 bin karakterle düz sıralıyordu. Karar: kart ~4,8 bin hedefle kurulur ve yalnız kural/tercih,
sabit not, acil iş ya da en yeni geçmiş sığmazsa 600'lük adımlarla 8,4 bin tavanına büyür (kural ve acil iş kaybı yok).
Global kartta "kapsamın kendi işi" ölçüt değildir (kasa kökü globaldir); bu cihazın, gecikmiş, 7 gün içinde vadesi
gelen ve 7 gün içinde açılan iş listelenir, kalanı tek sayı satırında (bayatlar ayrıca sayılır). Gece LLM bakımı işlere
dokunmaz: iş kapatma ya da taşıma eylemi ve doğrulaması yok, yanlış kapanan iş tam da kaçınılan kayıptır; kural
süzgeci kesin ve test edilebilir. Pano `uyari.ozet`'i doctor'la paylaşır; Telegram için yol, hedef ve hata metni
taşımayan `pano` nesnesi eklenir. Hash'ler diskte kalır, yalnız varsayılan metin çıktılarından düşer (`--detay`,
`--json` korur). OpenChamber ayar mantığı `bellek/ekler/openchamber/` altına taşındı; klasör yoksa çekirdek tam
çalışır, ek kod yalnız güvenilir motorla gelir. Yardım: komutlar gruplanır, hiçbiri kaldırılmaz ya da yeniden
adlandırılmaz. *Öldürücü:* `test_kart_sade`, `test_pano`, `test_show_multi`, `test_openchamber_ek`, `test_cli_yardim`.

**S-177 — Kayıt bakımı onay beklemez: çelişen ya da eskimiş kayıt iki modelin kararıyla arşivlenir (0.122.0, 2026-12-20)**

Kullanıcı isteği: birleştirme ve çelişki çözümü onay beklemeden yapılsın, mümkün olan her iş otomatik olsun. Canlı ölçüm
(kasa açıldığından beri): gece turu kendiliğinden 4 kayıt arşivledi, ajan elle 228; LLM denetiminin 42 kararından 7'si
"çelişki" çıktı ve kural gereği yalnız bekletildi, ne öneriye ne karta düştü; orta bant `merge` önerileri onay bekledi.
Karar: (1) LLM denetiminde iki model de `celiski` derse (yeni kayıt eskisini geçersiz kılıyor: değer, durum, sürüm ya da
seçim farklı) eski kayıt `archive_conflict` ile, `reason_code=celiski_yeni:<geçerli kayıt>` ve `authored_by=night`
olarak arşivlenir; kapı (`gate_check`), olasılık eşiği (`llm_min_prob`), gece çağrı tavanı ve `restore` aynen geçerli.
(2) Yetki: kullanıcının kendi kaydı ajan notuyla geçersiz kılınmaz; o çiftte çelişen ajan notu arşivlenir. (3) Orta bant
(S-66, `dup_review_jaccard`) artık insan onaylı öneri üretmez; bu çiftler zaten LLM adayıdır (`llm_candidate_jaccard`
daha düşük). Eski açık `dup-review-*` önerileri kayıtlara dokunmadan `.expired/`'a taşınır; elle yazılmış `merge`
önerisi `proposals approve` ile uygulanabilir. (4) Önbellek kuralı sürümlenir (`LLM_KURAL=2`): eski kuralla bekletilen
çiftler bir kez yeniden sorulur. Risk: S-67 ölçümünde karar modelinin 3 hatası "farklı→çelişki" yönündeydi, o zaman güvenli
yöndü; şimdi arşivletebilir. Kasa kopyasında deneme (gece zinciri, 2 bekletilmiş canlı çift): ilk istem, eski kaydın
yalnız bir parçası eskimiş olduğu kısmi çelişkide hâlâ geçerli bilgiyi taşıyan kaydı arşivledi. İstem daraltıldı: eski
kaydın TAMAMI geçersiz değilse `farkli`. Daraltılmış istemle iki canlı çift korundu; 6 sentetik çift (3 tam eskime, 1
kısmi, 1 farklı, 1 yinelenen) 6/6 doğru. Örnek küçük; karşı önlem ikinci modelin bağımsız `celiski` onayı ve
geri alınabilirlik, canlıda yanlış arşiv sayımı gerekir. LLM yoksa hiçbir kayıt değişmez. *Öldürücü:* `test_llm_night` (`Judge`, `NightLLM`),
`test_similar.NightTiers`.

**S-178 — Dışarı gönderen MCP araçları kullanıcıya sorulur (0.123.0, 2026-12-20)**

Ölçüm: kabuk kapısında dışarı gönderim PIN düzeyindedir, ama MCP aracı kabuktan geçmez. Kapı MCP aracına yalnız
korumalı vault yoluna yazıp yazmadığına bakıyordu. OpenCode eklentisi kancaya yalnız yazma adlı araçları gönderiyordu.
`opencode.json`'da izin kuralı yoktu (V2 varsayılanı `allow`). Ortak MCP Gmail ve Drive uçlarını her CLI'ya ekliyor. Ölçüm
anında V2 bunları yüklemiyordu (`opencode mcp list` boş), açık gizli kalmıştı. Karar: aracın adı (sunucu adı değil)
parçalanır; parçalardan biri gönderim fiiliyse (`send`, `post`, `publish`, `share`, `reply`, `forward`, `tweet`,
`invite`, `broadcast`, `comment`, `upload`) araç gönderim sayılır (`gonderim.mcp_gonderir`). Onayı yalnız insan versin
diye hostun kendi izin penceresi kullanılır. Claude Code'da kanca `ask` döner. agy'de (sorma yok) RET verilir, ajan işi
kullanıcıya bırakır. OpenCode'da `ortak.uygula` (setup, update, gece) küresel `opencode.json`'un `permissions` listesinin
sonuna `ask` kuralları ekler (`*_send*`, `*-send*`, `*Send*`…). Kullanıcının kuralları korunur; liste olmayan
`permissions` ezilmez, hata olarak bildirilir. MCP tanımlı değilse dosyaya dokunulmaz. Yanlış pozitifin bedeli bir
sorudur (`*_post*` `db_postgres_query`'yi de sorar). RESIDUAL-RISK: adı gönderim fiili taşımayan gönderim aracı ve
masaüstü denetimi (klavye/tıklamayla gönderim) yakalanmaz. Codex'in kanca eşleyicisi MCP araçlarını kancaya
yönlendirmez (Codex MCP araç adı doğrulanmadı). *Öldürücü:* `test_mcp_gonderim`.

**S-179 — Gece LLM'inde ilk yanıt süresi; yanıt başladıysa beklenir (0.124.0, 2026-12-20)**

Proje sahibi: "gece llm zaman aşımı süresini 5dk ya çıkar yanıt gelmeye başlarsa bekle mutlaka". Önceki düzen tek bir
düz süreydi (`BELLEK_LLM_TIMEOUT`): yavaş ama yanıt veren bir hesap (yavaş ücretsiz bir uç nokta) süreyi aşınca yanıtın
ortasında öldürülüyordu. Karar: opencode ve claude arka uçlarında `BELLEK_LLM_TIMEOUT` artık İLK YANIT süresidir. Bu
sürede yanıtın başladığını gösteren bir stdout satırı gelmezse ağaç öldürülür ve zincirin sonraki halkasına geçilir.
Yanıt başladıysa çağrı bitene kadar beklenir; yalnız takılan bir akışa karşı `llm_cli_max_seconds` (7200 sn,
`BELLEK_LLM_MAX_TIMEOUT`) tavanı vardır (`_proc.run_group_until_response`). Yanıt sinyali: opencode `--format json`
ilk olayı (`step_start`) sağlayıcı akışı başlayınca basar (ölçüm: açılış dahil 4,4 sn, metin 8,2 sn); claude
`--output-format stream-json --verbose --include-partial-messages` ile çalışır, açılış `system` satırları sinyal
sayılmaz, `stream_event`/`assistant`/`result` sayılır (ölçüm: `message_start` 1,0 sn). Son satır yine `result` olduğu
için ayrıştırıcı değişmedi. agy yanıtı tek parça verdiği için düz süre kalır. `Config.max_timeout` verilmezse eski
davranış (tek süre) korunur. RESIDUAL-RISK: sağlayıcı akış başlıklarını kuyruk beklerken erken gönderirse `step_start`
erken gelir ve bekleme tavana kadar uzar; tavanın 2 saat olması gece turunun 10 saatlik sınırına sığar ama birden çok
takılan çağrı turu kısaltabilir. *Öldürücü:* `test_ilk_yanit`, `test_llm_night.CLIBackend` (`test_s179_*`).


**S-180 — Sorguda konu etiketi, içerik ve ölçü ayrımı (2026-12-21)**

İki ortak terimin birden yalnızca parantez içindeki proje adından gelmesi, kasada yanıtı olmayan sorulara
ilgisiz notların dönmesine yol açıyordu. Ayrıca birden fazla bilgi istendiğinde başka başlıkların benzer
kayıtları ikinci hedefi ilk beşin dışına itebiliyordu. Sorgunun başında geçen başlık etiketlerine her durumda öncelik
veren denemeyi eledik. Güncel ve geçmiş kararlarda MRR@5 değerini 1,00'dan 0,75'e düşürdü.

- Sorguda tek sözcüklü bir adın ardından iki nokta ya da “için” geliyorsa veya sonda ayrı bir parantez varsa
  etiket ile içeriği ayır. En az iki farklı içerik terimi kalmadığında olağan arama kuralları geçerli.
  Etiket eşleştiğinde ayrıca içerik kanıtı ara. Etiketin yalnız bir kısmı eşleşmişse içeriğin kendisi
  olağan ayırt edici terim sayısına ulaşmalı. Etiketin tümü başlıkta yer alırsa sıralama ağırlığını
  `subject_mult` ile çarp. Etiket, kasa kapsamını veya özel kayıt izinlerini değiştirmez.
- “Kaç” veya “how many” ile sorulan birim, kayıttaki bir sayının hemen ardından geliyorsa
  başlık puanına ek kanıt sağlar. “Saat” ile “12 saatlik” gibi eşleşmelerde önek tahmini bu sayısal
  kanıtla kabul edilebilir. Birim kendi başına yeni aday oluşturmaz.
- S-137'deki küçük sözlüğe Türkçe ve İngilizce karşılıklar ekle. Örneğin “budget” ile “bütçe”
  aynı kavramı arar. Alternatif ağırlığı, tek terim eşiği, yazma yolu ve indeks biçimi korunur.

Ölçüm sırasında v1 ve v6 hatalarına bakıldı. Sonuçlar bu veri kümeleri üzerindeki değişimi gösterir.
Sınırlı sözlük, farklı kelimelerle anlatılan her ilişkiyi çözemez. Örnekler ve ters durumlar
`tests/test_recall_context.py` içinde, karşılaştırma [Holdout6 raporunda](../tests/holdout6/README.md).

**S-181 — Tam ifade, sayısal birim ve otomatik bağlamda benzer başlıklar (2026-12-21)**

Küçük sözlükteki bir ifadenin tamamı tek sözcükle karşılanabiliyor. “Saat dilimi” aramasında
“timezone” bu nedenle yeterli. Yalnızca “dilimi” içeren bir başlık yetersiz. Tam ifade kuralı
yalnızca sözcük sırası ve sorgunun tamamı sözlükteki adla eşleşirse uygulanır. Ek bir niteleyici
varsa olağan çok terimli arama kuralları geçerlidir. Önek tahmini, bilinen tam ifadeyi değiştirmez.

Sayısal sorularda “km” ile “kilometre” gibi karşılıklar, kayıtta sayıdan hemen sonra gelen birim
ile eşleştirilir. Birimler arasında hesaplama yapılmaz. S-180 konu çarpanı yalnızca sorudaki konu
başlığın başında yer aldığında uygulanır. Konu adının metinde rastlantısal olarak geçmesi yetersizdir.

Otomatik aramada aynı alanı bildiren kısa notlar için sıralamadan sonra, bütçe hesabından önce ek
bir denetim yapılır. Sıralama öncesinde eleme yapmak, daha iyi bir yanıtın mevcut olup olmadığını
bilemeden bilgi kaybına yol açabilirdi.

- Kapsam, kayıt türü, kaynak durumu ve yazarlık alanı aynı olmalı. Yalnızca gövdesi başlığını
  tekrarlayan `fact` ve `decision` kayıtları değerlendirilir.
- İlk üç içerik terimi bir ad ve ortak iki alan terimi olarak ele alınır. Aynı alan için
  en az üç farklı ad gerekir (`series_min_names`). Soru alan terimlerinden en az birini içermelidir.
- Daha üstteki bir yanıt sorulan adı ve diğer kaydın eşleştiği tüm sorgu terimlerini kapsıyorsa,
  sorulmayan ada ait sonuç çıkarılır. Sorulan adı ayrıca içeren kayıtlar ve kendine özgü ek
  eşleşmesi olanlar korunur. Çıkarılan sonuçlar `omitted_threshold` sayacına girer.
- Elle aramada (`explicit`) seri elemesi yapılmaz. Vektör katmanı ayrı çalışır ve kendi
  eşleşmelerini ekleyebilir. Kapsam, özel kayıt, tarih, izin ve oturum denetimleri değişmez.

Sınırları ve sonuçları [Holdout6 raporunda](../tests/holdout6/README.md) bulabilirsiniz.
Karşı örnekler `tests/test_recall_precision.py` içinde yer alır.

**S-182 — `bellek-servis` sormadan kurulan tek ek paket (2026-12-22)**

Proje sahibinin kararı: kasayı denetleyen ve yedekleyen servis motorun içine girmez, ek paket olarak kalır; yine de belleği kuran
herkese, Telegram olsun olmasın, sormadan kurulur. Bu karar, motorda
paket adı bulunmaması ve paketin yalnız kullanıcı isteyince kurulması kuralına (S-116), ayrıca kendiliğinden yalnız `kur`
ile kurulmuş paketlerin güncellenmesi kuralına (S-148) tek istisnadır; diğer paketlerde ikisi de geçerlidir. Motorun
kendiliğinden güncellenmesi ayrı karardır (S-183).

- Paketin sürümü, commit'i ve içerik özeti motorda sabittir (`bellek/servis_paketi.py`). Özet tutmazsa hiçbir şey kurulmaz ve
  çalıştırılmaz. Paket yalnız motor güncellemesiyle yenilenir; `extra otomatik` ona dokunmaz.
- `setup` kurar; `update` ve ayrık `update kontrol` eksikse tamamlar. Kancalar ağa çıkmaz. Soru yok, kapatma komutunu
  içeren tek satır var. Hata çağıranı düşürmez; yarım kurulum geri alınır, sonra yeniden denenir.
- `extra kapat bellek-servis` kalıcıdır; birimi elle silmek de kapatma sayılır. `BELLEK_SERVIS=0` ve `BELLEK_EXTRA=0` kurulumu engeller.
- systemd kullanıcı oturumu olmayan yer, misafir cihaz, varsayılan olmayan kasa ve elle kurulmuş kopya sessizce atlanır.
- Pakette yapay zekâ teşhisi ve paketin kendi motor güncelleyicisi varsayılan kapalıdır.
- Sıra: önce ek paket commit'i GitHub'da olur, sonra onu sabitleyen motor yayımlanır.

**S-183 — Motor yeni sürüme sormadan geçer (2026-12-22)**

Proje sahibinin kararı: bellek kuran herkeste motorun kendisi de yeni sürüme sormadan güncellenir. Bu karar S-71 ve
S-114'teki “kullanıcı onaylayınca kurulur” şartını kaldırır. Bildirim yalnız kendiliğinden kurulamayan sürüm için kalır.

- Tetik, kancanın başlattığı ayrık `guncelleme kontrol --oto` sürecidir; servis paketi olmayan sistemlerde de çalışır. Elle
  verilen `update kontrol` yalnız denetler.
- Yol aynıdır: `uygula` (etikete ileri sarma, `update`, duman testi, geri alma, `doctor`). Aynı anda tek güncelleme çalışır.
- Kullanıcı başında olmadığı için kural daha sıkıdır: kirli, başka dalda, ayrışmış ya da çekilemeyen klona dokunulmaz.
  Düşen sürüm yeniden denenmez; ikisinde de ajan durumu bildirir ve onayla kurmayı önerir.
- Kurulan sürüm bir gün boyunca her sohbette tek satırla, kapatma komutuyla haber verilir. Motor commit'i `(kendiliğinden)` yazar.
- `update kapat` ve `BELLEK_GUNCELLEME=0` kontrolü ve kurulumu birlikte kapatır. Eskiden kapatmış olan kapalı kalır.
- Yalnız resmi depodan (`turkerinal/bellek`) kurulur. Klonun `origin`i ya da `update ac --depo` adresi başkaysa ve etiket resmi
  depodakiyle aynı değilse `ertelendi`: ajan önerir, kullanıcı onaylarsa elle kurulur.
- Paketteki güncelleyici `uygula` çağırmaz, `guncelleme kontrol --oto` ister; aynı kurallar orada da geçerlidir.
- Denenip bırakıldı: yalnız proje sahibinin imzaladığı sürümü kurmak. Proje sahibi aynı gün vazgeçti; işi karmaşıklaştırıyor
  ve güvenlik yazılımlarına takılabilir. Yerine kaynak ayrımı geldi (S-184).
- Kabul edilen risk: sürüm etiketleri imzasızdır. Resmi deponun hesabını ele geçiren, bütün kurulumlarda kod
  çalıştırabilir. `BELLEK_GUNCELLEME_IMZA_ZORUNLU=1` imzasız etiketi reddeder.

**S-184 — Başka geliştiricinin paketi kurulumda onay ister (2026-12-22)**

Proje sahibinin kararı: sormadan kurma yalnız resmi bellek-extra kataloğundakiler içindir; başka geliştiricilerin yaptıkları
kurulumda kullanıcıdan onay ister.

- Ayrım kaynağa göredir: etkin katalog adresi `turkerinal/bellek-extra` değilse (çatal, başka sunucu, yerel klasör) `extra kur` onaysız
  kopyalamaz. Soru kaynağı, sürümü ve commit'i gösterir.
- Düzey PIN'dir: tek dokunuş işleri yeni kasada sorulmadan geçer (S-150), bu iş geçmemelidir.
- `kurulu.json` yabancı kaynağı saklar. `extra otomatik` (S-148) böyle paketi yenilemez, sürüm başına bir kez haber verir.
- Resmi katalogda sormadan kurulan tek paket `bellek-servis`tir (S-182). Ötekiler yalnız kullanıcı isteyince kurulur (kendi
  kararı); istek onay sayılır, ajan ikinci kez sormaz. Root, jeton, uzak onay, geniş yetki ve dosyanın üzerine yazma yine sorulur.
  Bu, S-116'daki “kurulum adımlarını kullanıcı onayıyla ajan uygular” kuralını resmi paketlerde değiştirir.

**S-194 — Zamanlanmış görevler OpenChamber'sız, web görevi araçsız modelle (2026-12-25)**

Proje sahibinin isteği: zamanlanmış görevler OpenChamber açık olmadan çalışsın; ajan web işlerini kendi hesaplarıyla,
canlı izlenebilen bir tarayıcıda yapabilsin.

- **Koşu motoru:** başlangıç iş yapılmadan önce yazılır, bitişi olmayan başlangıç bildirilir ama yinelenmez. `yaz` ve
  `oku`dan geniş web işi başlamış olabilirse başka modelle, telafiyle ya da yeniden denemeyle tekrar edilmez. Kaçan koşu
  en çok bir kez telafi edilir; 10 dakikadan az gecikme kaçmış sayılmaz (zamanlayıcının kendi koşusuyla çakışmasın).
- **Araçsız model:** modelin kabuğu, dosyası ve ağı yoktur; JSON ile adım ister, bellek denetleyip uygular. Reddedilen:
  modele tarayıcı aracını doğrudan vermek (sayfadaki yönerge o zaman bütün yetkiye ulaşır).
- **Yetki** `oku | form | tam`. Öğenin sınıfını modelin açıklaması değil sürücü belirler. Geri alınamaz ya da belirsiz adım
  `tam`da bile her seferinde sorulur. Onay öğeye, sayfaya, metne ve formdaki değerlere bağlıdır, bir kez kullanılır;
  sürücü tıklamadan hemen önce yeniden karşılaştırır. Parola, kod, kart ve dosya hiçbir yetkide yazılmaz.
- **PIN düzeyi:** oturum açmak, oturumla çalışmak, `form`, `tam`, `--finans` ve geri alınamaz adım otonom modda da
  kullanıcıya gider; otonom mod kendi onayını verirse bu sınırların anlamı kalmaz.
- **Oturum** kullanıcının kendi tarayıcısından ayrı profildir, girişi kullanıcı görünür pencerede yapar. Reddedilen:
  kullanıcının asıl tarayıcı profiline bağlanmak (bütün hesapları tek hatada açar). Oturumlu koşuda site sınırı ağ
  kafesiyle uygulanır; kafes kurulamazsa oturumlu koşu açılmaz.
- **Banka/yatırım/ödeme** yalnız `--finans`, `oku` yetkisi ve her seferinde onayla; zamanlanmış görevde kapalı.
- **Onaylanan iş kaydı:** iş dosyası ev klasöründedir, her ajan düzenleyebilir. PIN düzeyindeki web işinin özeti (istem,
  model zinciri, ön betik, siteler, yetki, oturum) onaydan sonra `.bellek/surucu/gorevler.json`a yazılır; koşu tutmayan
  işi çalıştırmaz. Takvim özete girmez. Sınır: aynı kullanıcıyla kod çalıştırabilen süreç bunu aşabilir; `--yaz`,
  `--on-betik` ve oturumsuz `oku` işlerinde iz yoktur.
- **Ön betik verisi** web işinde görevden ayrı, sayfayla aynı güvenilmeyen blokta gider: betik çoğu zaman dışarıdan metin
  getirir, görevle birleşirse oradaki e-posta ve adres "kullanıcı yazdı" sayılıyordu.
- Testler: `test_zamanla`, `test_zamanla_kosu`, `test_zamanla_takvim`, `test_web_gorev`. Sürücünün yeri: S-195.

**S-195 — Tarayıcı sürücüsü ek pakette, yalnız onaylı kopyasından çalışır (2026-12-25)**

Proje sahibinin kararı: "Ek pakete ayır". Motor herkeste sormadan güncellenir; tarayıcı ise ek program ister, yalnız
Linux'ta çalışır ve hesap oturumlarına dokunur.

- **Pakette** (`bellek-extra`, `tarayici`): sürücü, ağ süzgeci ve kafesi, oturum deposu, düğme sınıflandırması, banka ve
  geniş uzantı adları. Sınıflandırma sayfanın yapısını okumayı gerektirir; sürücüden ayrılması iki tarafı da karmaşıklaştırırdı.
- **Motorda:** görev döngüsü, araçsız model, `yetki` tablosu, PIN düzeyi ve onay sorusu, sınıfı yalnız yükselten ikinci
  denetim, site ve banka kararı, zamanlama. Paket bozuk olsa da onay sorusunu motor sorar.
- **Bağlantı geneldir:** motorda paket adı yoktur (S-116). `kur` kaydındaki bir paket `bellek-surucu.json` ile sürücü
  sunduğunu bildirir; arayüz `web_surucu` içinde yazılıdır ve yüklerken denetlenir. Hata iletileri yalnız arama sözcüğü verir.
- **Onaylı kopya:** paket klasörü projeler altındadır, ajan değiştirebilir ve `extra otomatik` (S-148) yeniler. Motor onu
  çalıştırmaz: PIN onayıyla `.bellek/surucu/` altına (kapıda korunur, git'e ve yedeğe girmez, her cihaz ayrı onaylar)
  kopyalar, her süreçte özeti karşılaştırır ve okuduğu baytları çalıştırır. Derlenmiş kopya okunmaz.
  Modül kendi kaynağını `__kaynak__` ile taşır; sürücü ayrı süreç açarken diski yeniden okumaz. Sembolik bağ reddedilir.
- **Onay sorusu** dosyaların indirilen katalog kopyasıyla aynı olup olmadığını söyler. Kopya da korunmaz: uyarıdır, kanıt değil.
- **Güncelleme:** `extra otomatik` paketi yeniler ama çalışan sürücü değişmez; kullanıcıya onay komutu bildirilir. Bedeli:
  güvenlik düzeltmesi de kullanıcı onaylayana kadar bekler.
- **Sürücüsüz motor:** `web` ve `zamanla --web` nedenini yazıp durur, iş kurulmaz, soru gitmez; öteki her şey çalışır.
- **Reddedilen:** paketten doğrudan çalıştırmak (onay ve özet anlamsızlaşır); sürümü motorda sabitlemek (S-182 gibi; her
  tarayıcı düzeltmesi motor sürümü isterdi ve motora paket adı girerdi).
- Sınır: kapı her kabuk yazımını durduramaz (RESIDUAL-RISK); hem dosyayı hem özet kaydını değiştiren bir süreç yakalanmaz.
  Motor dosyalarından farklı olarak bu klasör git'te izlenmediği için tur sonu taraması da görmez.
- Testler: `test_web_surucu`; pakette `test_tarayici`, `test_tarayici_vekil`, `test_web_uctan_uca` (gerçek tarayıcı, yerel sahte site).

**S-197 — Uydu cihazın onayı ana cihazın Telegram sohbetinden (2026-12-27)**

- İhtiyaç: ikinci cihazda bekleyen PIN düzeyindeki istek yalnız o cihazın terminalinden onaylanabiliyordu. Uzak onay tek
  cihazlıydı: motor mesajı kendi belirteciyle gönderir, basış o makinenin soketine gelir.
- Karar: uydu sırsızdır, root'a ait ayarında yalnız ana cihazın açık imza anahtarı ve kendi kimliği durur (`uyduonay`). Ana
  cihazdaki aracı SSH ile dinler, soruyu var olan `Istek` ile sorar (kod, deneme ve kilit aynı), kararı `ssh-keygen -Y` ile
  imzalar. İmza cihaz, istek, içerik özeti ve kararı kapsar; uydu kendi belleğindeki istekle doğrular. Terminal yolu değişmedi.
- **Reddedilen:** belirteci uyduya kopyalamak (sır çoğalır, `getUpdates` yine ana cihazda); uyduya ayrı bot (ikinci sohbet,
  belirteç ve kalıcı servis); imzasız SSH iletimi (uyduda aynı kullanıcının her süreci sokete yazabilirdi); ilk güveni
  Telegram'dan kurmak (güven yokken gelen onay doğrulanamaz, sudo parolası sohbete yazılmaz).
- Sınır: RESIDUAL-RISK OC-9. Testler: `test_uydu_onay`.

**S-198 — Kasa kutusu: cihazlar arası ajan işi, durum ve onay SSH'siz (2026-12-27)**

- İhtiyaç: cihazlar farklı ağlarda olacak; Telegram'dan verilen iş seçilen cihazın kendi ajanında yapılmalı. `bellek is` kasa
  dallarıyla taşınır: her durum bir commit, gecikmesi senkron aralığı, izni yalnız bellek komutları.
- Karar: kasanın özel deposunda cihaz başına tek ref, içinde ed25519 imzalı tek JSON. Yayın öncekinin yerine geçer, commit
  birikmez. Ref'i yalnız sahibi yazar; sıra numarası geri giden kutu reddedilir. İş komut taşımaz: ajan adı, proje adı, metin.
- Bir kez çalışma: `suruyor` diske fsync ile yazılmadan ajan başlamaz; başlamış iş hiçbir durumda kendiliğinden yinelenmez.
- Çakışma: iş başına dal ve worktree; hedef dala yalnız test geçince ve zorlamasız gönderilir.
- Uydu onayı (S-197) aynı satır iletişimini `ssh: "kasa"` ile kutudan taşır; güven yine karardaki imzadadır.
- **Reddedilen:** `bellek is` iznini ajanlara açmak (eski onay daha geniş yetkiye dönüşürdü); durumları kasa dalına yazmak
  (gürültü, 5 dakikalık taban); kesilen işi yeniden denemek (yan etki iki kez olurdu).
- Sınır: RESIDUAL-RISK OC-10, OC-11. Testler: `test_kutu`, `test_uydu_onay`.

**S-199 (0.138.0): arayüzden bağımsız soru katmanı.** Kullanıcı: proje tek CLI ve Telegram ile yönetilsin, OpenChamber yalnız seçenek olsun; Telegram'dan başlayan işin sorusu Telegram'a şıklı gelsin. Soru aracı olmayan başsız ajan tur sonunda `bellek-soru` bloğu verir; tek ayrıştırıcı `bellek/soru.py` (devir, kutu, `bellek soru ayikla`). Kutuda yeni iş durumu EKLENMEDİ (eski eş cihaz bilmediği durumu atardı): soru `sorular` alanında gider; projeli iş `inceleme`de kalır, birleştirilmez. Yanıtı yalnız kullanıcı verir, aynı oturuma döner. *Öldürücü:* `tests/test_soru.py`, `test_devir.IsTakibi`, `test_kutu.UctanUca`.

**S-200 — Yeni cihaz tek komut ve tek onayla (2026-12-27)**

- İhtiyaç: ikinci cihazda kimse bir şey çalıştırmadan kurulum, kasa, CLI'lar, hesaplar ve eşleştirme tek onayla bitsin.
- Karar: `cihaz kur` tek SSH bağlantısında salt okunur keşif yapar, tam listeyi PIN'le sorar, sonra yinelenebilir adımları yürütür
  (`cihazkur`). Onay imzalı ve 2 saatlidir; plan büyür ya da host, izin veya hedef değişirse yeniden sorulur.
- Eşleştirme: ana cihaz izin paketini imzalar (`esleme`), uydunun motoru doğrular: `authorized_keys`teki giriş anahtarı, onay anahtarı,
  cihaz, host, tek kullanımlık sayı, süre ve önceki izinler. İlk kabulden sonra onaylayan sabittir. Proje izni bu yolla açılmaz.
- Hesaplar: her cihazda resmî giriş; sayfalar sabit karar tablosuyla ilerler (`cihazgiris`), tanınmayan ekranda bırakılır.
- Cihaz yedeği artık imza anahtarlarını kasaya yazmaz; geçmişte yazılmış anahtar eşleştirmede yenilenir.
- **Reddedilen:** belirteç kopyalamak; `setup --cihazdan` (paketinde bot belirteci var); kasaya `core.sshCommand` yazmak (senkron
  reddeder); root ile kurulum.
- Sınır: RESIDUAL-RISK OC-12, OC-13. Testler: `test_esleme`, `test_cihazkur`; temiz Debian 13 sanal makinesinde uçtan uca.

**S-201 — Yeni cihaz ana cihazla aynı yetenekte; eşitleme 60 saniye (2026-12-27)**

- İhtiyaç (kullanıcı): ikinci, üçüncü cihaz ana cihazdaki yetki ve yetenekle çalışsın; eşitleme sağlıklı en kısa süreye insin.
- Karar: `cihaz kur`un varsayılanı tam profildir; aynı PIN'in listesinde açıkça yazar, `--dar` kapatır. İmzalı kapsama isteğe bağlı `tam`,
  `onay`, `projeler` eklendi; eski paket eski dar yetkiyi verir. Projede birleştirme izni açılamaz, var olan proje izni ezilmez.
- `tam` ajan kipi: Claude `auto`, Codex `workspace-write`, agy kum havuzu, OpenCode `--auto`. Tehlikeli iş `bellek iste` ile sorulur.
- Onay kanalı: uyduda root ayarı yoksa onaylayan, eşleştirmenin sabitlediği ana cihaz anahtarıdır. Root yetkisi ya da root'un onay
  ayarı kurulu cihazda bu yol kapalıdır (OC-14).
- Projeler: gizli depo başına ayrı anahtar ve `~/.ssh/config` takma adı; herkese açık depo anahtarsız ve yalnız okunur.
- Eşitleme: `senkron_min_aralik_sn` 300 → 60; hatada ikiye katlanır (en çok 598 sn). Yalnız sayaç dosyası değiştiyse gönderim 3600 sn'ye
  dek bekler; içeriksiz birleştirme commit'i de (yoksa iki cihaz dakikada bir birbirini tetikliyordu). Kutu servisi kasa dalını tek `ls-remote` ile izler, değişince eşitler; 5 dakikalık zamanlayıcı yedektir.
- Ölçüm: `ls-remote` 0,8–0,9 sn / 0,10 sn CPU (dizüstü), 2,1–2,3 sn / 0,02 sn CPU (uydu); boş `sync` 1,1–1,4 sn / 0,5 sn CPU ve 2,8–3,1 sn /
  0,64 sn CPU. GitHub'ın önerdiği sınır depo başına dakikada 6 gönderim: iki-üç cihaz 60 saniyede altında kalır.
  İki sanal cihazda kayıt ötekine 39, 61 ve 60 sn'de vardı; boşta 3 dakikada 0 commit; kutu servisi 341 sn'de 2,2 sn CPU kullandı.
- **Reddedilen:** 60 saniyenin altı (üç cihazda gönderim sınırına yaklaşır, pil yer); belirteç kopyalamak; tek anahtarı bütün depolara vermek
  (GitHub depo anahtarı tek depoya bağlanır, hesap anahtarı fazla yetkidir); uyduda bot çalıştırmak.
- Testler: `test_esleme`, `test_kutu`, `test_cihazkur`, `test_senkron_dalli`; iki temiz Debian 13 sanal makinesinde uçtan uca.

**S-202 — Anahtar yenilemede kesintisiz geçiş, yarım kurulumu geri alma (2026-12-28)**

- **Yenileme:** yeni çift aynı klasörde geçici adla üretilir, imzalayıp doğrular, sonra yer değiştirir; hata olursa eski çift kalır ve kurulum
  durur. İki dosyanın arasında ölen süreçten sonra açık yarı özel yarıdan onarılır.
- **Sabitlenmiş uydu:** onaylayan anahtarı değişirse paketi eski anahtar da imzalar (`eski`). Eski anahtar kasaya sızmış olduğu için tek
  başına yetmez: giriş anahtarının imzası, host ve tek kullanımlık sayı yine aranır. root'un sabitlediği anahtar bu yolla değişmez.
- **Geri alma (`cihaz kur --geri-al`):** her uzak adımdan önce ve sonra yolların izi alınır; kayıt kurulumun kendi numarasını taşır, biten
  kurulumun izi sonrakine karışmaz. İzin dosyaları kayıt düzeyinde geri alınır. Depo anahtarı eklenmeden önce yazılır. Uzağa ulaşılamasa da
  ana cihazdaki eşleşme ve depo anahtarları kalkar; komut kalanından sürer. Gönderilmemiş işi olan klasör silinmez.
  Kasadaki kanca dosyaları kaldırılmaz: ortaktır, silinmeleri eşitlemeyle ana cihazın kancalarını da silerdi (sanal cihazda görüldü).
  **Reddedilen:** hatada kendiliğinden geri alma (çoğu hata geçicidir, aynı komut kaldığı yerden sürer).
- **5 dakikalık zamanlayıcı kalır:** eşitlemeyi kutu servisi başlatır (değişince, en az 60 sn arayla; gerçek trafikte varış 35-55 sn).
  Zamanlayıcı yalnız servis kapalıysa ya da tetik kaçarsa devreye girer; kısaltmak hız kazandırmaz, boş ağ isteği ekler.

**S-203 — Gece denetimi düzeltmelerinin gözden geçirilmesi (2026-12-28)**

- 24 düzeltme alındı. Eski ve yeni kapı 60.913 gerçek geçmiş komutta karşılaştırıldı: yeni engel ya da gevşeme yok, 4 meşru
  `bellek iste` çağrısı artık tanınıyor.
- Değiştirilerek alınanlar: özel anahtar deseni (eşleşmeyen gruba geri başvuru, sıradan anahtarın gövdesini maskesiz bırakıyordu); systemd program yolunda
  `$$` (203/EXEC verir, yalnız argümanda kaçırılır); `gh api -f x=@y` (düz metindir) ve salt okuyan sorguda `$(…)` PIN istemez.
- Eklenen: `bellek iste … #'` yorumundan sonraki satır kapıdan gizlenebiliyordu; tırnak dışındaki `#` artık reddedilir.

**S-204 — Kutu işi durum kaybında yinelenmez; otonom mod uzak komutu onaylamaz (2026-12-28)**

- Sorun 1: durum dosyası yitince kurtarma, dosyanın varlığına bakıyordu. Ağsız açılış ya da `kutu ver` onu boş açınca kurtarma atlanıyor, sonucu veren
  cihaza ulaşmamış iş yeniden koşuyordu. Eski yedekten dönen dosya ve okunamayan kendi kutusu da aynı sonucu veriyordu.
- Karar: ölçü dosyanın varlığı değil sıra sayısıdır. Süreç başına bir kez, yerel durum kendi kutusundan gerideyse ondan tamamlanır; bu bitmeden iş
  alınmaz, kutu yayınlanmaz. Ajan başlamadan `basladi/<iş>` izi yazılır: iz varsa `kesildi`, izler duruyor ve bu işinki yoksa iş çalışır, izler de
  yittiyse `kesildi` (kullanıcı görür, isterse yeniden verir). **Reddedilen:** başlamadan önce yayını beklemek (ağsız çalışma biterdi).
- Sorun 2: `is calistir` tek dokunuş düzeyindeydi; otonom mod `onayli` seviyeyi fiilen `serbest` yapıyor, sonuca da `onay: insan` yazıyordu.
- Karar: izinli olmayan uzak komut PIN'dir. BELLEK_GUVENLI komutları otonom modda sorulmaz ve `onay: otonom` yazılır; `bellek`/`serbest` izinleri değişmedi.
- Testler: `test_kutu.DurumKaybi`, `test_isler.Izin.test_otonom_mod_uzak_komutu_onaylamaz`.

**S-205 — Öteki cihazın oturum özeti imzalı kutuda; ikinci denetim turu (2026-12-28)**

- Kaynak kancalardır; özet mevcut kutu yayınına eklenir, ayrı yayın ya da commit üretmez. Telden yalnız sabit sözlük etiketi, durum ve zaman geçer.
  Devredilen ve kutudan gelen işler dışarıdadır (iş listesinde zaten var). 10 dakika etkinliği olmayan ya da kutusu bayat oturum "çalışıyor" sayılmaz.
- Silme hedefinde `..`, sembolik bağdan sonra geliyorsa gerçek yola çevrilir (`shellgate._bagli_ust`). **Reddedilen:** yalnız `silme_duzeyi`nde
  düzeltmek; yol oraya sadeleşmiş geldiği için kapıda etkisizdi.
- **Reddedilen:** `yetenek.fark`ın iş iznini yalnız ana cihazın kendi listesine göre karşılaştırması: ana cihaz iş almıyorsa uydudaki eksik izin gizlenirdi.

**S-206 — Gece çağrı sınırı kesin, varsayılanı 10000 (2026-12-29)**

- Sorun: belgeler gecede 20 çağrı diyordu; kod koşu başına 100, bayat kayıt birikince 200 yapıyordu. Kullanıcının koyduğu 20 sınırıyla 120 çağrı ölçüldü.
- Karar (proje sahibi: "istek sınırı 10000 olsun default"): tek sınır vardır ve artmaz; S-125'in baskıda ek çağrı kuralı kalktı, eylem tavanının 2 katına
  çıkması durur. Sınır HTTP uç noktasında da sayılır ve `gece kur` onu silmez. Koşuyu pratikte iş miktarı ya da 10 saat (S-126) bitirir.
- Art arda 5 başarısız çağrıda koşu durur: eski 100 sınırı kota bitince boş denemeyi de kesiyordu, 10000 kesemez.
  Ayrı kart özeti modelinin hataları kendi içinde sayılır (0.143.1): özet durur, kart ve doktor kararları sürer.
- Ölçüm (sahte model, 300 bayat kayıt): varsayılan 200 → 300 çağrı (iş bitti), 20 sınırıyla 120 → 20. **Reddedilen:** sınırı tümüyle kaldırmak.
- Testler: `test_cagri_tavani`, `test_bakim_s125.Baski`, `test_s126.Butce`.

**S-207 — Zamanlanmış web sonucu yabancı metindir: kendiliğinden bağlama girmez, gösterilirken etiketlenir (2026-12-29)**

- Sorun: `--web` işinin sonucu kancanın yazdığı güvenilir kayıt gibi oturum kartına ve mesaj önü aramaya giriyordu; sayfadaki yönerge ajana ulaşabilirdi.
- Karar: kayıt durur ama kart, strict arama ve gece onarım istemi onu almaz. `recall`, `show`, `recap` açılan sitelerin alan adını ve bunun kullanıcının
  sözü ya da kararı olmadığını yazar (proje sahibinin isteği). Alan adını motor, tarayıcının açtığı adreslerden kaynağa yazar; model ve sayfa yazamaz.
- `show` sayfa metninin her satırını `│` ile işaretler. **Reddedilen:** başa ve sona sınır koymak (sayfa sahte sınır yazabilirdi); eski kayıtta siteyi
  metindeki adreslerden tahmin etmek ("bilinmiyor" yazılır); web sonucunu hiç saklamamak.
- **Bilinen:** etiket modeli uyarır, zorlamaz; kayıt dosyasını doğrudan açan ya da sonucu kendi kaydı olarak yazan ajanı kapsamaz.
- Testler: `test_zamanla_web_baglam`.

**S-208 — İşin modeli cihazdaki üç kademeli tablodan seçilir; sistem ölçer ve önerir, kullanıcı değiştirir (2026-12-29)**

- Sorun: devredilen ve zamanlanmış işler aracın varsayılan (çoğu kez en pahalı) modelinde koşuyordu; model adı elle yazılınca da bir ay sonra eskiyordu.
- Karar: `hafif`, `orta`, `guclu` kademelerinin her biri `araç:model#efor` zinciridir (`~/.config/bellek/model.json`). `devret --kademe` ve
  `zamanla --kademe` modeli iş anında çözer: çağıran, kotası dolu ve girişi düşmüş araç atlanır. Tablo yalnız kullanıcı onaylayınca ya da seçince
  değişir, her değişiklik `geri` ile alınır. Kullanım geçmişi ödeme izni vermez. Uygun model bulunmazsa kademeli iş başlamaz. Onaylı zamanlanmış iş onay anındaki araçların
  dışına çıkmaz; yoksa tabloyu değiştiren ajan işi daha geniş izinli araca taşıyabilirdi.
- Gün içi kota (kullanıcının isteği): model ve abonelik günde bir taranır, kota ise iş başlamadan (son bakış 10 dakikadan eskiyse) aracın kendisinden
  okunur. Dolu model yalnız o an atlanır; onay istemez, çünkü tablo değişmez ve kota açılınca sıra döner. Çalışırken takılan `yaz` devri kalan
  yerden sürdürülür (yeni modele önce var olan değişikliğe bakması söylenir); başında kimse olmayan zamanlanmış `yaz` işinde eski kural durur: başlamış iş
  devredilmez. Kademe dolunca yalnız üst kademeye çıkılır; alta düşmek kaliteyi sessizce düşürürdü.
- Döküm (`model_tara`) günde bir, ayrık süreçte, araçların kendi komutlarından alınır; model çağrılmaz, belirteç okunmaz. Cihazda kalır, kasaya
  girmez (cihazların araçları farklıdır). Kademe sınırı liste fiyatıdır; kota ağırlığı araçlarca açıklanmadığı için eldeki en yakın ölçü odur.
- Var olan tabloya en az dokunuşla öneri çıkar (yeni sürüm, kalkan model, sık dolan kota, eksik yedek); "daha iyi" bir model var diye
  kullanıcının sırası değiştirilmez. Ulaşılamayan araç geçici sayılır, tek taramada görünmeyen model silinmez.
- **Reddedilen:** işin zorluğunu metinden tahmin etmek (yanlış tahmin sessizce kaliteyi düşürür; kademeyi işi veren ajan yazar); onaysız geçiş;
  sohbetin kendi modelini değiştirmek (kullanıcının açık seçimidir, yalnız bilgi satırı); yönlendirici vekil ya da sürekli servis; modele
  kendini sınatmak (kota harcar); kıyas puanı tablosu tutmak (hızla eskir, bakım ister).
- **Bilinen:** Claude Code, OpenCode 2 ve agy'nin kota çıktısı belgelenmiş arayüz değildir; biçim değişirse kota "bilinmiyor" olur, iş durmaz. agy
  biçimi canlı araçla değil, belgeden ve `agy-kota` paketinden doğrulandı.
- Testler: `test_model_tara`, `test_model_secim`.

**S-209 — agy yalnız bubblewrap içinde çalışır (2026-12-29, 0.144.0)**

Ölçülen: agy 1.6.5'in `--sandbox`ı yalnız kabuğu kapatıyor; dosya aracı ve
"sandbox dışında çalıştır" isteği ev dizinindeki dosyaları sormadan okudu. Karar: `agy_kafes` beyaz listeyle yalnız projeyi, `~/.gemini`yi ve sistem
programlarını bağlar; Git ayarı, kancalar, kasanın motoru salt okunur; `--no-server` ile dışarıdaki ortak agy sunucusuna bağlanılmaz. bwrap yoksa iş
başlamaz. Kasada `oku` kipinde de kasa yazılabilir bağlanır (kancalar kayıt tutar); yazmayı agy'nin `plan` kipi keser.
- Giriş: oturum veri yolu bağlanmaz (`systemd-run --user` ile dışarı çıkılırdı); adresi ulaşılamaz verilince agy kendi giriş dosyasına düşüyor.
- **Reddedilen:** agy ret kuralları (proje de ev dizininin içinde), ayrı sistem kullanıcısı (yeni giriş ve izin ister).
- İş bitince `Kafes.bitir` yeni ajan ayarlarını (`.agents`, `.agent`, `_agents`, `_agent`, eklenti bildirimleri dahil) `.agy-karantina` ekiyle kenara alır, yeni Git deposunun ayarını beyaz listeyle yeniden yazar:
  olmayan dosya önceden bağlanamaz. Var olan `.agents`/`.agent`/`_agents`/`_agent` kökleri salt okunur bağlanır. SIGTERM/SIGHUP `kesinti_koru` ile ayıklamayı hemen çalıştırır; SIGKILL sonrası kurtarma kaydı (`~/.local/state/bellek/agy-kafes/`) bir sonraki kafes açılışında ya da bot yoklamasında `yarim_temizle` ile temizlenir. Projesiz `tam` iş bütün projeleri değil tek yeni klasörü alır.
- Yazılabilir proje altındaki bağların sırası üstten alta zorlanır (`_sirala`): sonradan bağlanan üst klasör alttaki salt okunur bağı örterdi.
- **Kalan:** ağ açık (X11'in soyut soketi dahil); agy girişi ve eski konuşmaları içeriden görünür; SIGKILL sonrası kurtarma çalışmadan önce o klasörde elle kafessiz agy açılırsa dar bir pencere kalır.
- `bellek/agy_kafes.py` telegram-yonlendirici'de de aynen durur; biri değişince öteki de değişir.

**S-210 — Öteki cihazların parolası anahtar kasasında mühürlü durur; ajan kullanır ama göremez (2026-12-30)**

Proje sahibinin isteği: kendi cihazlarına erişirken parolayı her seferinde yazmamak. Parola işletim sisteminin anahtar kasasında dursun, ajan hiç
görmesin, geniş ya da geri alınamaz komutta onay istensin, isteğe bağlı şifreli yedek yalnız özel kasaya gitsin.

**"Sudo parolası saklanmaz" kuralı (S-48) nasıl değişti.** Bu cihazın sudo parolası yine SAKLANMAZ; ajanın sudo'ya parola beslemesi yine her zaman RET.
Yeni olan: öteki cihazların sudo parolası saklanabilir. S-48'in ret gerekçeleri tek tek:

| S-48'in gerekçesi | S-210'daki karşılığı |
|---|---|
| Ajanın kullandığı parola modelin bağlamına girer | Ajanın süreci düz parolayı hiç almaz: kasadan mühür okur, root'a ait aracıya mühür verir. Aracı parolayı içeren çıktıyı göstermez |
| Vault git ile izlenir, yedeklenir, her oturuma girer | Kasaya yalnız kullanıcı açarsa, kurtarma anahtarına mühürlü kopya girer; çözen anahtar hiçbir dosyada yoktur. Adres listesi cihazda kalır |
| Gizli bilgi taraması bunu engellemek içindir | Tarama aynen sürer; muafiyet eklenmedi |
| Sınırsız root, istem enjeksiyonunu felakete çevirir | Root sınırsız değildir: aracı yalnız gövdesindeki sabit katalogu çalıştırır; hedef, host anahtarı ve izinli işlemler mührün içindedir |

**Tasarım.** `bellek yetki kur cihaz-araci` (yalnız adı yazılırsa) root'a ait tek dosyayı ve anahtarlarını kurar; sudoers onu argümansız çağırmaya
izin verir. `bellek cihaz parola-ekle` kullanıcının terminalinde parolayı aracının açık anahtarına mühürler (`sifre.py`: X25519, HKDF, HMAC), Secret
Service'e ya da KWallet'a koyar. `bellek yetki calistir <işlem> --cihaz <ad>` mührü aracıya standart girdiden verir; aracı parolayı yalnız `ssh`in
girdisine yazar. Onay S-49'un kanalıdır; geniş işler PIN düzeyidir, otonom modda da sorulur. Yalnız okuyan iki işlem sorulmaz.

**Neden mühür.** Anahtar kasası açıkken aynı kullanıcının her süreci kaydı okuyabilir (`secret-tool lookup`); ajan da o kullanıcıdır. Düz parola
koymak "ajan görmez" sözünü yalnız kancaya bırakırdı. Mühürle bu sınırı işletim sistemi tutar.

- SSH girişi parolayla değil aracının kendi anahtarıyladır (`restrict`); giriş parolası saklanmaz. `ssh` giriş parolasını girdiden almaz, `sshpass` gerekirdi.
- `parola-iptal` aracıya kalıcı ret yazdırır: kopyalanmış mühür ve git geçmişindeki yedek de çalışmaz. `cihaz cikar` bunu kendisi yapar.
- Reddedilen parola yeniden denenmez: hedefteki hesap kilitlenmesin.
- Yedek S-133'ten farklıdır: orada gizli anahtar parolayla kilitli olarak kasadaydı, burada hiçbir yerde değildir. S-134 cihaz parçaları için geçerlidir.
- **Reddedilen:** kasaya düz parola; dosyaya sessizce düşmek (kasasız sistem: S-211); hedefi ve izinleri root'a ait listede tutmak (her ekleme sudo isterdi);
  serbest komut; aracının verilen açık anahtara yeniden mühürlemesi (ajan kendi anahtarını verip parolayı açardı: bu yüzden yedek yalnız eklerken alınır).
- **Kalan riskler:** [device-passwords.tr.md](device-passwords.tr.md) ve RESIDUAL-RISK DP-1…DP-10. En önemlisi: hedefteki hesaba girebilen biri (o
  hesaba SSH anahtarı olan ajan dahil) kabuk başlangıç dosyasıyla parolayı yakalayabilir; onay kancadadır, aracı zorlamaz.
- Testler: `test_cihazaraci`, `test_cihazparola`.

**S-211 — Masaüstü anahtar kasası olmayan sistem: mühür root'un deposunda (2026-12-30)**

- İhtiyaç (kullanıcı): S-210, KWallet olmayan, yalnız Debian minimal kurulu cihazda da çalışsın.
- Karar: Secret Service ve KWallet yoksa kayıt aracının `kayit/` klasöründe durur (root, 0700/0600). Aracı mührü geri vermez, yalnız özetini
  söyler; kullanım isteği `kayitli` der, mührü aracı kendisi okur. Masaüstü kasası varsa davranış değişmez ve oradaki kayıt başka yerde aranmaz.
- Sessiz değildir: ilk kayıtta fark söylenir ve sorulur (oturum parolasıyla kilitli değil, disk şifrelemesi önem kazanır; DP-10).
- Debian minimal engelleri açık iletiyle söylenir: `openssh-client`, `sudo`, hesabın sudo yetkisi, root olarak çalışan bellek. Kurulum betiği
  `su` kabuğunda da çalışır (PATH'te sbin olmayabilir). `apt-guncelle` ayar dosyası sorusunda durmaz (var olan dosya korunur) ve kilidi 2 dk bekler.
- Eşleşmiş cihaz (S-201): root yetkisi kurulunca eşleştirme onayı kapanır (OC-14); `yetki kur` artık bunu ve çözümünü yazar. Parola eklerken
  eşleşmiş cihazda ayrı hesap önerilir: ajan bellek hesabına zaten girebilir (DP-1).
- **Reddedilen:** kullanıcının ev dizininde dosya (aynı kullanıcının her süreci mührü kopyalar); `gnome-keyring`i başsız kurmak (açmak için yine
  parola gerekir); çekirdek anahtarlığı (yeniden başlatınca silinir); TPM'e bağlamak (sanal makinede çoğu kez yok, donanım değişince kayıt açılmaz).
- Testler: `test_cihazaraci`, `test_cihazparola` (`MasaustuYok`), `test_esleme`. Canlı deneme: iki ayrı Ubuntu 24.04 kökü (`debootstrap
  --variant=minbase`; masaüstü, D-Bus ve başta sudo yok). Gerçek Debian 13 kurulumunda henüz denenmedi.

**S-212 — Cihaz parolası inceleme düzeltmeleri: yerel liste güvenilir girdi değildir (2026-12-30)**

İnceleme S-210'da beş açığı sahte değerlerle yeniden üretti. Üçünün ortak nedeni: `cihaz-parola.json`u aynı kullanıcının her süreci yazabilir, ama
kod onu kullanıcının sözü sayıyordu.

- **Yedek anahtarı:** parola sorulduktan sonra listeden yeniden okunuyordu; araya konan anahtara parola mühürleniyordu. Artık kullanıcının onayladığı
  anahtar `ekle`ye verilir; liste o arada değişmişse hiçbir şey kaydedilmez. Yedek kapalıysa ekranda yazar.
- **Hedef:** yenilemede kayıttan alınmaz, kullanıcı yazar; kayıttan farklıysa uyarılır.
- **İzin:** yenileme daraltmayı korur ve ekranda gösterir; genişletmek `--islem hepsi` ister.
- **Servis:** `servis-yeniden-baslat` durmuş birimi başlatmaz, takma adı kabul etmez; kapatan, uyutan ya da root kabuğu açan birimleri aracı reddeder.
  PIN düzeyindeki iş tek dokunuşla yapılamasın.
- **İptal:** dolu liste hatadır, "tamam" denmez; sınırı aşan dosya kırpılıp okunmaz, aracı durur. (Yarım kalan iptalin kayıtta beklemesi S-213 ile kalktı.)
- Adı değişen cihaz kimliğiyle bulunur; `%` içeren IPv6 adresi `ssh` ayarında kaçışlanır.
- **Reddedilen:** servis işlemini bütünüyle PIN'e almak (sık ve geri alınır iş); `try-restart` (hata vermiş servisi açmaz, sessizce geçer); listeyi
  imzalamak (imza anahtarı da aynı kullanıcıda olurdu).
- Testler: `test_cihazaraci`, `test_cihazparola`. Gerçek cihazda henüz denenmedi.

**S-213 — Geçerli mührü aracı tutar; iptal ve geri yükleme yerel listeye dayanmaz (2026-12-30)**

Bağımsız inceleme S-212'den sonra üç orta açık buldu: ad değişip parola yenilenince `cihaz cikar` kaydı bulamıyordu; iptal edilecek kimlik
kullanıcının yazılabilir listesinden alınıyordu; `parola-geri` SSH anahtarını ekleyeceği hedefi aynı listeden okuyordu.

- **Karar:** `/etc/bellek-cihaz-araci/gecerli` (root, 0600) her ad için çalışabilen TEK mührün kimliğini ve kasadaki cihaz kimliğini tutar. Mühür
  önce aracıya tanıtılır (`kaydet`), sonra anahtar kasasına yazılır: dışarı çıkmış her mühür ya geçerlidir ya iptal listesindedir. Önceki mühür
  aynı kilit altında, yenisi geçerli olmadan iptal edilir; edilemezse yenisi kaydedilmez. S-210'da hedefi root'ta tutmak her ekleme sudo ister diye
  reddedilmişti; burada root'ta yalnız kimlik durur ve aracı zaten parolasız çağrılır.
- **Ad değişimi:** yenileme cihaz bağını korur; yeni adla ekleme eski addaki mührü iptal eder; adı başka cihaz almışsa ekleme durur.
- **Geri yükleme:** hedef, kapı ve SSH kimliği açılan mühürden gelir; kullanıcı hesabı yazar. Giriş parolasını soran `ssh`, `~/.ssh/config` okumaz.
- **Servis:** toplu güncelleme birimleri ve etkin olmayan `oneshot` işler reddedilir (`apt-daily-upgrade` tek dokunuşla PIN düzeyini aşmasın).
- **İptal yalnız aracının sözüyle bildirilir:** o adla geçerli kayıt yoksa `parola-iptal` hata verir ve geçerli adları yazar (listede adı
  değiştirilen kayıt "iptal edildi" dedirtiyordu). `parola-durum` listeyi aracıyla karşılaştırır. İptal listesinin kendisi kilitlenmez; herkes
  okuduğu için kilidi tutulup iptal bekletilebilirdi, yerine 0600 `kilit` dosyası kullanılır.
- **Geri yükleme geçerli kaydı düşürmez:** aynı cihazın başka adla geçerli kaydı varsa yedek geri konmaz.
- **Yarım iş başarı sayılmaz:** listede kaydı olmayan ad silinirken kurulu ama ulaşılamayan anahtar kasası hatadır. Bozuk tek yedek geri
  yüklemeyi durdurmaz; `eylemler` alanı eksik kayıt reddedilir. `cihaz kur --geri-al` da parolayı iptal eder; `--json` iptal ayrıntısını verir.
- `cihaz cikar` parola iptali bitmezse 1 döner. Liste ve yedek değerleri ekrana denetim karaktersiz yazılır.
- **Bedeli:** aynı kullanıcının süreci sahte kayıt tanıtıp gerçeğini iptal ettirebilir (DP-11). Parola açılmaz; yeniden yazmak gerekir.
- `test_onayla_telegram_kanali` kapsayıcıda düşüyordu: ürün, ilk kullanıcı ad alanı dışında bilerek reddeder. Test artık iki durumu da kurar.
- Testler: `test_cihazaraci`, `test_cihazparola`. Gerçek cihazda henüz denenmedi.

**S-214 — Parola kaydetmeden önce denenir; giriş numaralı menüden ya da Telegram'dan yapılır (2026-12-30)**

- **Neden:** `parola-ekle` önce kaydedip sonra deniyordu: yanlış parola çalışan eski kaydı iptal ediyordu. Kullanıcı ayrıca uzun komut yazmadan ve
  telefondan girebilmek istedi.
- **Akış:** `hazirla` (mühür) → `dene` (aracının `sina` isteği, hiçbir yere yazmaz) → kullanıcı Kaydet der → `kaydet`. Paket düz parola taşımaz.
- **Yanlış parola sınırı aracıdadır:** hesap (kullanıcı + SSH kimliği) başına 15 dakikada 2. Hak parola gönderilmeden ayrılır, belirsiz sonuç da hak yer,
  başarı eski yanlışları silmez. Kaydedilmiş ama cihazın henüz kabul etmediği mühür de aynı sayaçtan geçer; yoksa `kaydet` + `calistir` tahmin yolu olurdu.
  Geçerli kayıt mührün özetine bağlıdır: mührü açık anahtarla herkes üretebildiği için yalnız kimliğe bakmak, bilinen kimlikle sayılmayan tahmin
  yolu bırakıyordu (bağımsız denetim bulgusu). Kabul edilmiş kayıt sonradan reddedilirse yeniden sayaca girer;
  hak orada önceden ayrılmaz: uzun işler birbirini engellemesin. Bedeli, parolası değişmiş cihaza eşzamanlı isteklerle aynı eski parolanın
  ikiden çok gidebilmesidir (tahmin değildir, DP-11).
  Parola ancak uzak taraf hazır işaretini basınca gönderilir; işaretten sonra kopan bağlantı hak yer. Yoksa araya giren bir aktarıcı yanlış
  parolada bağlantıyı keserek sınırsız deneyebilirdi (ikinci denetim bulgusu). İşaretten önceki ağ hatası hak yemez.
  SSH anahtarı eklenirken aynı parolayla yapılan giriş denemesi bu sayaca girmez: ajan onu aracı olmadan da yapabilir, sınırı cihazın SSH'si koyar.
- **Telegram (kullanıcı kararı):** parola düz iletiyle gelir, bot siler. Daha güvenli yollar (yalnız terminal, uçtan uca şifreli form) sunuldu; kullanıcı
  kolaylığı seçti, risk DP-14'te açık yazıldı. Bot `parola-uzak` sürecinin girdisine yazar; parola argümana, ortama ya da dosyaya girmez.
- **Telegram'da dar kapsam:** yeni kayıt yalnız okur, kapsam aracıdaki kayıttan okunur (yerel listeden değil), yedek alınmaz (kurtarma anahtarının izi orada onaylanamaz), SSH kimliği değişmişse akış durur.
- **Bu cihazın parolası menüde yoktur:** S-48 geçerli; saklamak yeni yetenek getirmez, yalnız sızabilecek bir sır ekler.

**S-215 — Debian'da resmi depodan kurma ve yetim temizliği: plan önce, onay plana bağlı (2026-12-31)**

- **İhtiyaç (kullanıcı):** ana cihazdaki `resmi-paket-kur` ve `yetim-paketler` ikinci (Debian) cihazda da aynı onay sınırlarıyla olsun. S-210 "paket adı alan iş yok"
  diyordu; bu karar onu yalnız `apt-kur` için daraltır.
- **Neden parola aracısında:** uydu cihaza yerel `sudoers` kurmak oradaki Telegram onayını kapatır (OC-14). Aracı ana cihazdadır, eşleştirmeye dokunmaz.
- **Resmi depo nasıl zorlanır:** cihazın kaynak listesi hiç okunmaz; geçici liste yalnız `deb.debian.org` + Debian arşiv anahtarıdır. `Origin: Debian` denetimi
  yetmezdi: üçüncü taraf depo kendini öyle tanıtabilir. `contrib` ve `non-free` yoktur; kurarken dışarıdan dosya indiren paketler oradadır.
- **Plan:** `…-plan` özet (sha256) basar, asıl işlem o özeti ister ve kendi planını yeniden hesaplar. Kaldırma ya da yükseltme içeren kurulum RET.
- **Düzey:** kurma tek dokunuş, kaldırma PIN (S-144'teki pacman karşılıkları gibi). Kurulum sınırı 250 paket (pacman 150): Debian paketleri daha küçük parçalı,
  masaüstüsüz cihazda `ffmpeg` tek başına 170'i aşıyor.
- **Yetim denetimi:** kütüphane adı paket dışı dosyalarda düz metin aranır (`readelf` Debian'da kurulu olmayabilir); fazladan engel güvenli yöndür. Shebang,
  Debian alternatives, bağ olan klasörler ve tam yolla kullanım da aranır. Okunamayan dosya "temiz" sayılmaz, temizlik durur. Denetim dosyaları yalnız root'a açıktır.
- **Kaldırma:** `autoremove` değil, onaylanan adlarla `dpkg --remove`; kilit beklenmez, böylece onaydan sonra oluşan yetim listeye giremez.
- **Görülemeyen:** AppImage'ın sıkıştırılmış içindeki kütüphane bağları (bu yüzden `fuse` ailesi korunur), `/opt`un derin klasörleri 1 MB'tan büyük betikler,
  600 MB'tan büyük programlar, yalnız `import` ile kullanılan `python3-*` modülleri ve kullanıcının elle çalıştırdığı komutlar.
- **Deneme:** yalıtılmış Debian 13 kökünde gerçek apt ile: kurma, `trusted=yes` + `Origin: Debian` sahte depo (yok sayıldı), yükseltme gerektiren kurulum (RET), betik ve cron
  kullanımı (RET), değişen plan (RET), temizlik.
- **Kalan risk:** Debian paketinin kurulum betiği root çalışır ve servis başlatabilir; onay metni bunu söyler.
