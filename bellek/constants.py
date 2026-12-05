"""Eşikler ve bütçeler — VERİ olarak tutulur (D12).

Her satır bir `ref` taşır: ya bir fixture bandı (`fixture:<bant>`) ya da
`PROVISIONAL` (ölçülecek). Kodun hiçbir yerinde bu tablo dışında sihirli eşik
bulunmaz; `tests/test_constants.py` bunu doğrular. Bir değeri değiştirmek, ilgili
fixture bandını kırmızıya döndürebilmelidir.

Sınıflar (17 §2.3): BAŞLANGIÇ = testle değişir, VARSAYILAN = gerekçeyle değişir.
"""

from __future__ import annotations

CONSTANTS: dict[str, dict] = {
    # --- kayıt şeması ---
    "text_max_chars": {"value": 500, "class": "BASLANGIC", "ref": "fixture:passage_coverage"},
    "body_max_chars": {"value": 20000, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    "slug_max_words": {"value": 5, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    "slug_max_chars": {"value": 60, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    # --- retrieval: aday + kapı + sıralama (17 §8.5) ---
    "candidate_cap": {"value": 200, "class": "BASLANGIC", "ref": "fixture:multi_term_shared"},
    "g_multi": {"value": 0.30, "class": "BASLANGIC", "ref": "fixture:multi_term_shared"},
    "g_single": {"value": 0.20, "class": "BASLANGIC", "ref": "fixture:single_term_rare"},
    # Tek terimli sorguda terim notların bu oranından fazlasında geçiyorsa ayırt edici
    # değildir ve dönmez (single_term_common). r_idf kapısı küçük vault'ta tek başına
    # yetmez: N=40'ta her notta geçen terimin r_idf'i 0,249 > g_single (bkz. DECISIONS.md S-07).
    "single_term_max_df_ratio": {"value": 0.60, "class": "BASLANGIC", "ref": "fixture:single_term_common"},
    # Açık (elle) sorgu modu: tek ortak terim yeterli, ama terim nadir olmalı. Kanca yolu
    # (otomatik enjeksiyon) bu modu KULLANMAZ: orada yanlış pozitif bağlam kirliliğidir.
    # Deney 5 (2026-12-03): 0,60→0,90; kapsamlı CLI sorgusuyla birlikte ayar kümelerinde CLI recall@5 0,900→0,917,
    # alakasız 521→449; kör v5'te recall@5 aynı, alakasız 265→213. Yalnız CLI'ı etkiler.
    "explicit_term_r_idf": {"value": 0.90, "class": "BASLANGIC", "ref": "fixture:explicit_single_shared"},
    # Küçük vault'ta oran gürültülüdür: df ≤ bu mutlak sayı olan terim her zaman ayırt edicidir.
    "disc_min_df_abs": {"value": 3, "class": "BASLANGIC", "ref": "fixture:single_term_common"},
    "min_shared_cap": {"value": 2, "class": "BASLANGIC", "ref": "fixture:multi_term_shared"},
    # S-79 vektör araması (isteğe bağlı). τ'lar holdout v2'de önceden sabit kuralla seçildi, kör v3'te sınandı
    # (kanca 0,58→0,75; CLI 0,70→0,87); fixture/test vektörsüz koştuğu için PROVISIONAL.
    "vektor_tau_strict": {"value": 0.45, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    "vektor_tau_explicit": {"value": 0.35, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    "vektor_lex_keep": {"value": 3, "class": "VARSAYILAN", "ref": "test:test_vektor"},
    "vektor_fill": {"value": 5, "class": "VARSAYILAN", "ref": "test:test_vektor"},
    "vektor_timeout_strict_ms": {"value": 800, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    "vektor_timeout_explicit_ms": {"value": 5000, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    "vektor_idle_s": {"value": 7200, "class": "VARSAYILAN", "ref": "test:test_vektor.ConfigTest.test_idle_is_two_hours"},
    # Geçici dizindeki (deneme/test) vault'un sunucusu: 2026-11-30'da unutulan /tmp kasası ~700 MB'ı 1,8 saat tuttu.
    "vektor_idle_tmp_s": {"value": 300, "class": "VARSAYILAN", "ref": "test:test_gecici_temizlik.BostaKalma"},
    "boost_name": {"value": 10.0, "class": "BASLANGIC", "ref": "fixture:boost_scale"},
    "boost_due_task": {"value": 25.0, "class": "BASLANGIC", "ref": "fixture:boost_scale"},
    "boost_done_task": {"value": -50.0, "class": "BASLANGIC", "ref": "fixture:boost_scale"},
    # Boost'lar r_idf ağırlığıyla (≈0..1) aynı ölçeğe getirilir: etkin boost = boost * boost_unit.
    # Alan ağırlığı (BM25F benzeri): iddia/başlık metninde geçen sorgu teriminin r_idf'i
    # ağırlığa (1 + title_weight) katıyla girer. Çarpımsal olduğu için korpus ölçeğinden
    # bağımsızdır; mutlak boost (0,15) uzunluk cezasını yenemiyordu (title_salience bandı).
    "title_weight": {"value": 1.0, "class": "BASLANGIC", "ref": "fixture:title_salience"},
    "boost_unit": {"value": 0.01, "class": "BASLANGIC", "ref": "fixture:boost_scale"},
    "missing_score_mult": {"value": 0.4, "class": "BASLANGIC", "ref": "fixture:stale"},
    "stale_score_mult": {"value": 0.7, "class": "BASLANGIC", "ref": "fixture:stale"},
    # --- blok (passage) ---
    "block_floor": {"value": 0.20, "class": "BASLANGIC", "ref": "fixture:passage_coverage"},
    "block_coverage_cap": {"value": 4, "class": "BASLANGIC", "ref": "fixture:passage_coverage"},
    "block_max_chars": {"value": 800, "class": "BASLANGIC", "ref": "fixture:passage_coverage"},
    # --- bütçe (karakter = Unicode kod noktası) ---
    "recall_limit": {"value": 5, "class": "BASLANGIC", "ref": "fixture:budget"},
    # 3000/5000'den 4500/3500'e: sabit companion belgeleri (Core, Last-Session) 3000'lik kartta
    # anlam taşıyan satırı kesiyordu (canlı vault, 2026-11-12). S-64 (2026-11-16): kart 7000 — kart oturum
    # başına bir kez girer (tur başı birikmez); 4500'de 11 tercihten 4'ü, 8 dersten 1'i sığıyordu. Claude Code
    # hook çıktısı tavanı (10.000) olay başınadır: kart + kuyruk ~7.800 altında kalır.
    # S-65 (2026-11-16): kart 8400 — canlı vault'ta 7000'de ders 6/8, karar 1/5, oturum 1/3'tü. Kuyruk en
    # uzun hâliyle (64 karakterlik kapsam + PROJE_GIT + KULLANICI_KOMUT) 1069 karakter; 8400 + 2 + 1069 = 9471.
    "recall_budget_chars": {"value": 3500, "class": "BASLANGIC", "ref": "fixture:budget"},
    # S-73 (0.24.0): İngilizce üstbilgi +253, kural metinleri sıkılaştırıldı, kuyruk (dil kuralı dahil) 1096
    # karakter; kart 8400 kalır: 8400 + 2 + 1096 + 220 = 9718 ≤ 9720 (`hook_output_max_chars`). Vault kökünde kuyruk kısalır.
    "card_budget_chars": {"value": 8400, "class": "BASLANGIC", "ref": "fixture:budget"},
    "inject_total_chars": {"value": 11900, "class": "BASLANGIC", "ref": "fixture:budget"},
    # --- güven (confidence = w(type) × m(status)) ---
    "w_user": {"value": 1.0, "class": "BASLANGIC", "ref": "PROVISIONAL"},
    "w_file": {"value": 0.9, "class": "BASLANGIC", "ref": "PROVISIONAL"},
    "w_tool": {"value": 0.8, "class": "BASLANGIC", "ref": "PROVISIONAL"},
    "w_url": {"value": 0.7, "class": "BASLANGIC", "ref": "PROVISIONAL"},
    "m_fresh": {"value": 1.0, "class": "BASLANGIC", "ref": "PROVISIONAL"},
    "m_stale": {"value": 0.7, "class": "BASLANGIC", "ref": "fixture:stale"},
    "m_missing": {"value": 0.4, "class": "BASLANGIC", "ref": "fixture:stale"},
    # --- yazma yolu ---
    "echo_window_seconds": {"value": 86400, "class": "BASLANGIC", "ref": "fixture:injection_echo"},
    "lock_exit_code": {"value": 75, "class": "VARSAYILAN", "ref": "test:test_vault.ParallelWrite"},
    "chain_depth_warn": {"value": 5, "class": "BASLANGIC", "ref": "PROVISIONAL"},
    # doctor: aktif file-kaynaklı kayıtlarda stale+missing oranı bunu aşarsa uyarı (önceden kodda gömülüydü).
    "stale_ratio_warn": {"value": 0.06, "class": "VARSAYILAN", "ref": "test:test_coverage.DoctorThresholds"},
    # --- gece turu / öneri ---
    "proposal_ttl_days": {"value": 7, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    "proposal_merge_ttl_days": {"value": 30, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    "dup_jaccard": {"value": 0.80, "class": "BASLANGIC", "ref": "fixture:recall_dup"},
    # S-66: iki kademe. dup_jaccard ve üstü kendiliğinden arşivlenir; bu eşik ile dup_jaccard arası yalnız
    # insan onaylı `merge` önerisi üretir. Canlı vault ölçümü: yakın konu ≠ aynı olgu (0,27-0,39 çiftler).
    "dup_review_jaccard": {"value": 0.50, "class": "BASLANGIC", "ref": "test:test_similar"},
    # Yazma anı uyarısı: engellemez, yalnız ajana "benzer kayıt var" der.
    "write_similar_jaccard": {"value": 0.40, "class": "BASLANGIC", "ref": "test:test_similar"},
    # S-67: LLM gece denetimi (`bellek night --llm`). Karar modeli eler, sohbet modeli doğrular.
    # Aşama 1 (karar) ve aşama 2 (onay) aynı sohbet istemini kullanır (S-115). PROVISIONAL: gerçek kayıtla yeniden ölçülecek.
    "llm_decision_model": {"value": "deepseek-v4.1-flash", "class": "BASLANGIC", "ref": "PROVISIONAL"},
    "llm_confirm_model": {"value": "deepseek-v4.1-flash", "class": "BASLANGIC", "ref": "PROVISIONAL"},
    # S-86: kart bakımı (gece, kullanıcı kararıyla öneri değil doğrudan uygulama): sohbet modeli önerir, ikinci çağrı doğrular.
    "llm_card_model": {"value": "deepseek-v4.1-flash", "class": "BASLANGIC", "ref": "PROVISIONAL"},
    "card_tidy_max": {"value": 5, "class": "VARSAYILAN", "ref": "PROVISIONAL"},          # gece başına en çok uygulanan eylem
    "doktor_bakim_max": {"value": 10, "class": "VARSAYILAN", "ref": "test:test_doktorbakim"},  # gece başına doktor bakımı eylemi (S-120)
    "llm_min_prob": {"value": 0.85, "class": "BASLANGIC", "ref": "PROVISIONAL"},   # karar modeli 'ayni' olasılığı
    "llm_candidate_jaccard": {"value": 0.25, "class": "BASLANGIC", "ref": "PROVISIONAL"},
    "llm_max_pairs": {"value": 20, "class": "VARSAYILAN", "ref": "PROVISIONAL"},         # gece başına model çağrısı üst sınırı
    # S-108: CLI arka ucu (opencode/claude) için gece başına toplam çağrı tavanı ve çağrı zaman aşımı (abonelik kotasını korur).
    "llm_cli_max_calls": {"value": 20, "class": "VARSAYILAN", "ref": "test:test_llm_night.CLIBackend"},
    "llm_cli_timeout_seconds": {"value": 240, "class": "VARSAYILAN", "ref": "test:test_llm_night.CLIBackend"},  # ölçüm 2026-12-05: deepseek-v4.1-flash uzun istemde 60-75 sn
    "night_min_interval_seconds": {"value": 72000, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    # --- telemetri (N0) ---
    # recall_log yeniden kurmada taşınır; sınırsız büyümesin diye en yeni bu kadar satır tutulur
    # (~90 sorgu/gün ölçüldü, 2026-11-15: ≈3 yıl).
    "recall_log_max_rows": {"value": 100000, "class": "VARSAYILAN", "ref": "test:test_coverage.RecallLogReason"},
    # --- kart ---
    "card_recent_episodes": {"value": 3, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    "card_recent_decisions": {"value": 5, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    # S-65: karar/oturum satırının karttaki tavanı (kimlik korunur, kesme ` […]` ile görünür; tam metin
    # `bellek show <id>`'de). Tercih ve ders satırları tavanlanmaz: ajan kuralı bütün görmeli.
    "card_line_max_chars": {"value": 260, "class": "VARSAYILAN", "ref": "test:test_recall_inject.CardOrderAndCap"},
    # --- canlı proje satırı ve pinned bayatlığı (S-72) ---
    # Kart başlığındaki tek satır: alias deposundan YEREL git sorgusu (ağ yok), her çağrı en çok bu kadar bekler.
    "live_git_timeout_seconds": {"value": 1.0, "class": "VARSAYILAN", "ref": "test:test_pinned_live.LiveLine"},
    # Konu kırpma sınırı: kart satırı kısa kalsın (token artmasın).
    "live_subject_max_chars": {"value": 60, "class": "VARSAYILAN", "ref": "test:test_pinned_live.LiveLine"},
    # HEAD sha'sına göre önbellek: depo sık commit alıyorsa dosya sınırsız büyümesin.
    "live_cache_entries": {"value": 50, "class": "VARSAYILAN", "ref": "test:test_pinned_live.LiveLine"},
    # Pinned belgedeki `Durum (YYYY-AA-GG)` bu günden eskiyse doctor uyarır (engellemez).
    "pinned_stale_days": {"value": 14, "class": "VARSAYILAN", "ref": "test:test_pinned_live.DoctorStale"},
    # Pinned dosyası kart özet tavanının bu katını aşarsa doctor uyarır (dosya bölünmeli/yenilenmeli).
    "pinned_oversize_factor": {"value": 2.5, "class": "VARSAYILAN", "ref": "test:test_pinned_live.Excerpt"},
    # S-71: yeni sürüm bildirimi için kanca çıktı tavanından ayrılan en çok 220 karakter (bildirim yalnız yeni sürüm varsa girer).
    "guncelleme_bildirim_max_chars": {"value": 220, "class": "VARSAYILAN", "ref": "test:test_guncelleme.Bildirim"},
    "guncelleme_aralik_saat": {"value": 6, "class": "VARSAYILAN", "ref": "test:test_guncelleme.Kontrol"},
    "guncelleme_hata_aralik_saat": {"value": 6, "class": "VARSAYILAN", "ref": "test:test_guncelleme.Kontrol"},
    "guncelleme_hatirlat_gun": {"value": 7, "class": "VARSAYILAN", "ref": "test:test_guncelleme.Bildirim"},
    # S-65: Claude Code tek kanca çıktısını 10.000 karakterin üzerinde kırpar. Kart + kuyruk bu güvenli
    # sınırın altında kalmalı; doctor etkin kart bütçesi + en uzun kuyruğu buna göre denetler.
    # S-71: tavan 9.500 + yeni sürüm bildirimi payı 220 = 9720.
    # S-89: `bellek show` tek çağrıda en çok bu kadar kimlik alır (fazlası hata, hiçbiri işlenmez) ve çoklu çıktı
    # bu karakter tavanına kadar BÜTÜN kayıt basar; sonrası "atlandı" diye listelenir (ilk kayıt her zaman basılır).
    # 24.000 ≈ bir tam gövde (body_max_chars 20.000) + birkaç küçük kayıt; kartın üç katından az.
    "show_max_ids": {"value": 10, "class": "VARSAYILAN", "ref": "test:test_show_multi.Limits"},
    "show_multi_max_chars": {"value": 24000, "class": "VARSAYILAN", "ref": "test:test_show_multi.Limits"},
    "hook_output_max_chars": {"value": 9720, "class": "VARSAYILAN", "ref": "test:test_recall_inject.CardOrderAndCap"},
    # S-74: kaynak dosyası bu boyutu aşarsa `catch_up` yenilemesi onu OKUMAZ (kayıtlı durum korunur); yeni kayıtta
    # yalnız ilk bu kadar bayt okunur. Yoksa dev bir dosya (ör. 485 MB SQLite) kancayı zaman aşımına sokuyordu.
    "source_max_bytes": {"value": 8 * 1024 * 1024, "class": "VARSAYILAN", "ref": "test:test_denetim_s74_c.SourceCap"},
    # --- medya ---
    "asset_warn_bytes": {"value": 5 * 1024 * 1024, "class": "BASLANGIC", "ref": "PROVISIONAL"},
    "asset_max_bytes": {"value": 25 * 1024 * 1024, "class": "BASLANGIC", "ref": "PROVISIONAL"},
    # --- skill ---
    "skill_name_max": {"value": 40, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    "skill_desc_max": {"value": 100, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    "skill_when_max": {"value": 300, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    "skill_body_max_lines": {"value": 200, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    # --- kanca ---
    "stop_gate_min_edits": {"value": 1, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    # Kanca içi zaman bütçesi (sn), kurulan host zaman aşımının altında (install: 5 sn, SessionEnd 3 sn):
    # yorumlayıcı açılışı ve çıktı için ~1 sn pay. Git çağrıları kalan bütçeyle sınırlanır; commit'e
    # yetmeyecekse ERTELENİR (sonraki tur/SessionEnd), yarıda kesilmez.
    "hook_budget_seconds": {"value": 4.0, "class": "VARSAYILAN", "ref": "test:test_bakim.HookBudget"},
    "hook_end_budget_seconds": {"value": 2.0, "class": "VARSAYILAN", "ref": "test:test_bakim.HookBudget"},
    # `git add` + `git commit` başlamadan önce kalması gereken asgari bütçe (büyük vault ölçümü: ~0,3 sn).
    "git_write_reserve_seconds": {"value": 1.0, "class": "VARSAYILAN", "ref": "test:test_bakim.HookBudget"},
    # Oturum kilidi en çok bu kadar beklenir; alınamazsa kanca kilitsiz (durum kaydetmeden) çalışır.
    "session_lock_timeout_seconds": {"value": 1.5, "class": "VARSAYILAN", "ref": "test:test_bakim.SessionLockTimeout"},
    # --- bakım ---
    # Oturum durum dosyası (yakalanan istemler) saklama süresi. `--session` ile eski oturumun alıntısı
    # doğrulanabilir; bir ay, bir işe geri dönme penceresini kapsar. Temizlik gece turunda ve doctor --fix-safe'te.
    "session_retention_days": {"value": 30, "class": "VARSAYILAN", "ref": "test:test_bakim.SessionRetention"},
    # Host dosyası yedeği (`<dosya>.bak.N`): en yeni bu kadarı kalır.
    "host_backup_keep": {"value": 3, "class": "VARSAYILAN", "ref": "test:test_bakim.BackupPrune"},
    # `.git/index.lock` bu yaştan eskiyse ve depoda çalışan git süreci görünmüyorsa bayat sayılır (doctor).
    "git_stale_lock_seconds": {"value": 600, "class": "VARSAYILAN", "ref": "test:test_bakim.StaleGitLock"},
    # --- CLI'lar arası devir (bellek devret) ---
    # 1: devredilen taraf yeniden devredemez (ping-pong ve maliyet patlaması yok).
    "devir_max_depth": {"value": 1, "class": "VARSAYILAN", "ref": "test:test_devir.Guards"},
    "devir_timeout_seconds": {"value": 900, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    # Nota yazılan çocuk CLI çıktısının tavanı. Tam çıktı başka yerde tutulmaz: hafıza özet taşır,
    # transkript değil; uzun çıktı git'e (ve push edilirse uzağa) girmesin.
    "devir_output_chars": {"value": 4000, "class": "VARSAYILAN", "ref": "test:test_gizlilik.DevirCap"},
    # --- gizlilik (push öncesi denetim) ---
    # Taranan nesne/blob sayısı ve toplam bayt tavanı: komut elde kalmalı, geçmiş büyüdükçe süresiz
    # yavaşlamamalı. Tavan aşılırsa rapor "kısmi" der (sessiz eksik tarama yok).
    "gizlilik_max_objects": {"value": 20000, "class": "VARSAYILAN", "ref": "test:test_gizlilik.Bounds"},
    "gizlilik_max_blobs": {"value": 4000, "class": "VARSAYILAN", "ref": "test:test_gizlilik.Bounds"},
    "gizlilik_max_total_bytes": {"value": 64 << 20, "class": "VARSAYILAN", "ref": "test:test_gizlilik.Bounds"},
    "gizlilik_examples": {"value": 8, "class": "VARSAYILAN", "ref": "test:test_gizlilik.Report"},
    # --- otomatik senkron (S-61) ---
    # Kancanın art arda tetiklediği otomatik senkronlar arasındaki en kısa aralık (sn): her Stop/SessionStart
    # ağa çıkmasın; insan onaylı kurulumdan sonra cihazlar kendiliğinden eşitlenir.
    "senkron_min_aralik_sn": {"value": 120, "class": "VARSAYILAN", "ref": "test:test_otosenkron.Kanca"},
    # S-69: oturum başında kart kurulmadan önce yapılan SINIRLI çekim (fetch) bütçesi (sn) ve ardışık oturum açılışları
    # arasındaki en kısa aralık. Kanca host zaman aşımı 5 sn: fetch en çok bu kadar bekler, yetmezse arka plana bırakılır.
    "senkron_baslangic_cekim_sn": {"value": 2.0, "class": "VARSAYILAN", "ref": "test:test_otosenkron.Gecis"},
    "senkron_cekim_min_aralik_sn": {"value": 10, "class": "VARSAYILAN", "ref": "test:test_otosenkron.Gecis"},
    # Uzak deponun private olduğu doğrulaması bu kadar saat önbellekte kalır (her push'ta API çağrısı yok).
    "senkron_gizlilik_cache_saat": {"value": 1, "class": "VARSAYILAN", "ref": "test:test_otosenkron.Gizlilik"},
    # Doğrulama yapılamıyorsa (çevrimdışı, gh yok) son BAŞARILI doğrulama bu kadar güne kadarsa push'a izin
    # verilir; daha eskiyse gönderim atlanır (private olduğu bilinmeyen depoya sessizce yazılmaz).
    "senkron_gizlilik_azami_gun": {"value": 7, "class": "VARSAYILAN", "ref": "test:test_otosenkron.Gizlilik"},
    # Otomatik senkron açıkken bu kadar gün başarılı senkron yoksa doctor uyarır.
    "senkron_uyari_gun": {"value": 3, "class": "VARSAYILAN", "ref": "test:test_otosenkron.Durum"},
    # Art arda bu kadar otomatik senkron hatası doctor'da uyarıdır (sessiz bozulma yok).
    "senkron_ard_arda_hata": {"value": 3, "class": "VARSAYILAN", "ref": "test:test_otosenkron.Durum"},
    # Art arda hata eşiği aşılmış VE son başarılı senkrondan bu kadar saat geçmişse kritik: doctor HATA, kartta
    # dikkat satırı (kısa ağ kesintisi gürültü yapmaz; yedeğin saatlerce geride kalması sessiz geçmez).
    "senkron_kritik_saat": {"value": 6, "class": "VARSAYILAN", "ref": "test:test_otosenkron.Durum"},
    # Çalışan otomatik senkron işaretçisi (pid) bu yaştan eskiyse bayat sayılır ve yeni tetiklemeyi engellemez.
    "senkron_kilit_bayat_sn": {"value": 1800, "class": "VARSAYILAN", "ref": "test:test_otosenkron.Kanca"},
    # --- fixture tabanı (Faz 0') ---
    "fixture_recall5_floor": {"value": 0.90, "class": "BASLANGIC", "ref": "fixture:tr32"},
    "fixture_mrr_floor": {"value": 0.85, "class": "BASLANGIC", "ref": "fixture:tr32"},
}


def get(name: str):
    """Tanımsız ad istisnadır; sessiz varsayılan yok (A1)."""
    try:
        return CONSTANTS[name]["value"]
    except KeyError:
        raise KeyError(f"tanımsız sabit: {name}") from None
