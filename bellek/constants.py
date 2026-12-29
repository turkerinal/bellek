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
    # Aynı alanı taşıyan kısa kayıtlarda ayrı bir seri sayılması için asgari ad sayısı.
    "series_min_names": {"value": 3, "class": "BASLANGIC", "ref": "test:test_recall_precision"},
    # Sorgunun konusuyla eşleşen başlık etiketi. Yalnız sıralamada kullanılır.
    "subject_mult": {"value": 1.5, "class": "BASLANGIC", "ref": "test:test_recall_context"},
    "boost_unit": {"value": 0.01, "class": "BASLANGIC", "ref": "fixture:boost_scale"},
    # Denetim 2026-12-11: kişisel asistan sorusu çoğu kez bir tercih/kuralı arar; tercih ve dersler aynı sözcüksel
    # skorda episode/fact'in önüne geçer. Otomatik kanca episode'ları (oturum özeti, "kayıt yazılmadı") geri itilir.
    # Kapıyı değiştirmez, yalnız sıralamayı; fixture/holdout aynı kalır, ref'teki test sırayı ölçer.
    "kind_mult_preference": {"value": 1.25, "class": "BASLANGIC", "ref": "test:test_recall_tur_agirligi"},
    "kind_mult_lesson": {"value": 1.25, "class": "BASLANGIC", "ref": "test:test_recall_tur_agirligi"},
    "hook_episode_mult": {"value": 0.75, "class": "BASLANGIC", "ref": "test:test_recall_tur_agirligi"},
    # S-137: yakın anlam alternatifiyle eşleşen terim r_idf'inin bu katıyla sayılır (asıl sözcük önde kalır).
    # Kapıyı değiştirmez; 0,9'un altında olduğu için alternatif tek başına açık sorgu kapısını (explicit_term_r_idf) açmaz.
    "yakin_anlam_agirlik": {"value": 0.8, "class": "BASLANGIC", "ref": "test:test_recall_yakin_anlam"},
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
    # Tur ekinde adı geçen konuların toplam payı; kalanı aramaya ayrılır. 2/3: ~1600-1900 karakterlik konular (8-9 kural)
    # yine tam gelir, aramaya en az 2-3 kayıtlık yer kalır (gerçek kasa ölçümü 2026-12-14).
    "topic_share_max": {"value": 0.67, "class": "BASLANGIC", "ref": "test:test_tur_eki_kesinlik.KalabalikKonu"},
    # S-73 (0.24.0): İngilizce üstbilgi +253, kural metinleri sıkılaştırıldı, kuyruk (dil kuralı dahil) 1096
    # karakter; kart 8400 kalır: 8400 + 2 + 1096 + 220 = 9718 ≤ 9720 (`hook_output_max_chars`). Vault kökünde kuyruk kısalır.
    "card_budget_chars": {"value": 8400, "class": "BASLANGIC", "ref": "fixture:budget"},
    # Kart sadeleştirme (2026-12-19): kart HEDEFİ ~4.8k; `card_budget_chars` tavandır. Hedefe sığmayan tercih/kural varsa
    # kart (yalnız varsayılan bütçede) adım adım tavana kadar büyür: kural kaybı yok, büyüme önce kurallara gider.
    "card_target_chars": {"value": 4800, "class": "VARSAYILAN", "ref": "test:test_kart_sade.Butce"},
    "card_grow_step_chars": {"value": 600, "class": "VARSAYILAN", "ref": "test:test_kart_sade.Butce"},
    # S-154: karta sığmayan tercih/ders ilk mesajın kanca çıktısıyla gelir (tavan olay başınadır): bu pay + tur başı
    # arama bütçesi (3500) + bildirimler kanca tavanının altında kalır. Artanı sonraki mesajlara kalır.
    "card_overflow_chars": {"value": 3500, "class": "VARSAYILAN", "ref": "test:test_kartozet.KartDisi"},
    # S-154: kural özeti yazma/denetim çağrısının süresi (yalnız bu az sayıdaki çağrı; genel sınır `llm_cli_timeout_seconds`).
    "kart_ozet_timeout_seconds": {"value": 300, "class": "VARSAYILAN", "ref": "test:test_kartozet.Ozet"},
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
    "card_tidy_max": {"value": 25, "class": "VARSAYILAN", "ref": "PROVISIONAL"},          # gece başına en çok uygulanan eylem
    "doktor_bakim_max": {"value": 50, "class": "VARSAYILAN", "ref": "test:test_doktorbakim"},  # gece başına doktor bakımı eylemi (S-120)
    # S-125: canlı ölçüm (2026-12-06..10): ortak 20 çağrılık gece bütçesini önce çalışan kart bakımı tüketiyor, doktor
    # bakımı gecede 2-9 bayat kayıt sorabiliyordu; bayat oran günlerce %7-8.7 kaldı. Doktora ayrılan pay:
    "doktor_cagri_payi": {"value": 40, "class": "VARSAYILAN", "ref": "test:test_bakim_s125.Butce"},
    # Bayat oran uyarı eşiğinin bu katına ulaşınca o koşuda doktor eylem tavanı 2 katına çıkar.
    "bakim_baski_orani": {"value": 0.75, "class": "VARSAYILAN", "ref": "test:test_bakim_s125.Baski"},
    # "tut" kararı sonsuza dek önbellekte kalmaz: bu kadar gün sonra koşulsuz, dosya/yeni kayıt kümesi değiştiyse
    # en az `_ara_gun` sonra yeniden sorulur (her gün değişen CHANGELOG her gece çağrı yemesin).
    "bakim_tut_tekrar_gun": {"value": 7, "class": "VARSAYILAN", "ref": "test:test_bakim_s125.Onbellek"},
    "bakim_tut_ara_gun": {"value": 3, "class": "VARSAYILAN", "ref": "test:test_bakim_s125.Onbellek"},
    # Modelsiz taşıma: eski alıntı aynı git deposunda başka izlenen dosyada harfi harfine geçiyorsa (yeniden adlandırma,
    # çeviri kardeşi) gecede en çok bu kadar kayıt yeniden çapalanır.
    "doktor_tasima_max": {"value": 50, "class": "VARSAYILAN", "ref": "test:test_bakim_s125.Tasima"},
    # Kart payı: bütçenin bu oranı kadar küçük kartta sığmayan tercih/ders, taşma olmadan bakıma girer.
    "kart_pay_orani": {"value": 0.10, "class": "VARSAYILAN", "ref": "test:test_bakim_s125.KartPay"},
    # Art arda bu kadar koşuda düşen zincir halkası, son düşüşten bu kadar gün zincirin sonuna alınır (geçici).
    "zincir_dusme_esigi": {"value": 2, "class": "VARSAYILAN", "ref": "test:test_bakim_s125.Zincir"},
    "zincir_dusme_gun": {"value": 3, "class": "VARSAYILAN", "ref": "test:test_bakim_s125.Zincir"},
    "llm_min_prob": {"value": 0.85, "class": "BASLANGIC", "ref": "PROVISIONAL"},   # karar modeli 'ayni' olasılığı
    "llm_candidate_jaccard": {"value": 0.25, "class": "BASLANGIC", "ref": "PROVISIONAL"},
    "llm_max_pairs": {"value": 100, "class": "VARSAYILAN", "ref": "PROVISIONAL"},         # gece başına model çağrısı üst sınırı
    # Koşu başına toplam model çağrısı tavanı (CLI ve HTTP). Proje sahibi: "istek sınırı 10000 olsun default" (2026-12-29).
    # Bu sayıya pratikte ulaşılmaz; koşuyu iş miktarı ve `gece_azami_sure_saat` bitirir. Bozuk ya da kotası bitmiş model
    # yüzlerce boş deneme yapmasın diye art arda `llm_ard_hata_max` başarısız çağrıdan sonra koşu durur.
    "llm_cli_max_calls": {"value": 10000, "class": "VARSAYILAN", "ref": "test:test_cagri_tavani"},
    "llm_ard_hata_max": {"value": 5, "class": "VARSAYILAN", "ref": "test:test_cagri_tavani"},
    # S-126: proje sahibi bütçeleri 5 katına çıkardı ("gece ve gündüz llm bütçelerini 5 kat arttır"). Ölçülen çağrı
    # süresi 60-75 sn, zaman aşımı 240 sn: 200 çağrı en kötü durumda ~13 saat sürer ve 15:30 bakım
    # turuyla çakışırdı. Tur bu kadar saatten sonra yeni çağrı yapmaz (zarif bitiş; systemd TimeoutStartSec +1 saat).
    "gece_azami_sure_saat": {"value": 10, "class": "VARSAYILAN", "ref": "test:test_s126.Sure"},
    # S-179: llm_cli_timeout_seconds opencode/claude için İLK YANIT süresidir; yanıt başladıysa çağrı bu tavana kadar
    # beklenir (proje sahibi: "yanıt gelmeye başlarsa bekle mutlaka"). Tavan yalnız takılan akışa karşı güvenliktir.
    "llm_cli_max_seconds": {"value": 7200, "class": "VARSAYILAN", "ref": "test:test_llm_night.CLIBackend"},
    "llm_cli_timeout_seconds": {"value": 120, "class": "VARSAYILAN", "ref": "test:test_llm_night.CLIBackend"},  # ölçüm 2026-12-05: deepseek-v4.1-flash uzun istemde 60-75 sn; S-126: proje sahibi 240→120
    "night_min_interval_seconds": {"value": 72000, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    # --- telemetri (N0) ---
    # recall_log yeniden kurmada taşınır; sınırsız büyümesin diye en yeni bu kadar satır tutulur
    # (~90 sorgu/gün ölçüldü, 2026-11-15: ≈3 yıl).
    "recall_log_max_rows": {"value": 100000, "class": "VARSAYILAN", "ref": "test:test_coverage.RecallLogReason"},
    # --- kart ---
    "card_recent_episodes": {"value": 2, "class": "VARSAYILAN", "ref": "test:test_kart_sade.Gecmis"},
    # Kart sadeleştirme: bu kadar günden eski karar/oturum kartta yer tutmaz; her bölümün en yenisi yaşından bağımsız
    # kalır (uzun aradan sonra açılan projede son bağlam görünsün). Hepsi `bellek recall`/`recap` ile erişilir.
    "card_history_max_days": {"value": 21, "class": "VARSAYILAN", "ref": "test:test_kart_sade.Gecmis"},
    # Kart sadeleştirme: kapsam dışı, bu cihaza atanmamış açık iş yalnız vadesi geçmişse ya da bu kadar gün içindeyse
    # kartta; ötekiler tek sayı satırına iner (`bellek task list`).
    "card_task_soon_days": {"value": 7, "class": "VARSAYILAN", "ref": "test:test_kart_sade.Isler"},
    # İkinci denetim 2026-12-12: vadesiz açık iş bu kadar gün hiç güncellenmediyse kartta yaşıyla işaretlenir; ajan
    # kullanıcıya hâlâ geçerli mi diye sorabilir (canlıda 25 günlük ve aslında yapılmış işler kartı dolduruyordu).
    "card_stale_task_days": {"value": 14, "class": "VARSAYILAN", "ref": "test:test_kart_s2.BayatIs"},
    "card_recent_decisions": {"value": 3, "class": "VARSAYILAN", "ref": "test:test_kart_sade.Gecmis"},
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
    "guncelleme_bildirim_max_chars": {"value": 450, "class": "VARSAYILAN", "ref": "test:test_guncelleme.Bildirim"},
    "guncelleme_aralik_saat": {"value": 6, "class": "VARSAYILAN", "ref": "test:test_guncelleme.Kontrol"},
    "guncelleme_hata_aralik_saat": {"value": 6, "class": "VARSAYILAN", "ref": "test:test_guncelleme.Kontrol"},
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
    # `devret --review` istem tavanı (karakter; istem argv'de taşınır, POSIX tek argüman 128 KiB, Windows'ta 28000'e
    # iner). Diff kalan yere sığmazsa kırpılır ve istemde yazar; inceleyici tam dosyayı kendisi okuyabilir.
    "inceleme_istem_chars": {"value": 60000, "class": "VARSAYILAN", "ref": "test:test_inceleme.Prompt"},
    "inceleme_test_timeout_seconds": {"value": 600, "class": "VARSAYILAN", "ref": "PROVISIONAL"},
    # --- gizlilik (push öncesi denetim) ---
    # Taranan nesne/blob sayısı ve toplam bayt tavanı: komut elde kalmalı, geçmiş büyüdükçe süresiz
    # yavaşlamamalı. Tavan aşılırsa rapor "kısmi" der (sessiz eksik tarama yok).
    "gizlilik_max_objects": {"value": 20000, "class": "VARSAYILAN", "ref": "test:test_gizlilik.Bounds"},
    "gizlilik_max_blobs": {"value": 4000, "class": "VARSAYILAN", "ref": "test:test_gizlilik.Bounds"},
    "gizlilik_max_total_bytes": {"value": 64 << 20, "class": "VARSAYILAN", "ref": "test:test_gizlilik.Bounds"},
    "gizlilik_max_log_bytes": {"value": 16 << 20, "class": "VARSAYILAN", "ref": "test:test_gizlilik.GunlukSurumleri"},
    "gizlilik_examples": {"value": 8, "class": "VARSAYILAN", "ref": "test:test_gizlilik.Report"},
    # --- otomatik senkron (S-61) ---
    # Kancanın art arda tetiklediği otomatik senkronlar arasındaki en kısa aralık (sn): her Stop/SessionStart
    # ağa çıkmasın; insan onaylı kurulumdan sonra cihazlar kendiliğinden eşitlenir.
    # Oturum sonu da (SessionEnd/SessionIdle) aralığa UYAR; tetik kaybolmaz, aralık dolunca gecikmeli süreçle gider (S-69).
    # 2026-12-27 (S-201, kullanıcı isteği: sağlıklı en kısa süre; 300'dü): GitHub depo başına dakikada 6 gönderim önerir;
    # 60 sn ile üç cihaz birden çalışsa 3 gönderim eder, kutunun yayınlarına pay kalır. Boş senkron 0,5 sn işlemci (ölçüm).
    "senkron_min_aralik_sn": {"value": 60, "class": "VARSAYILAN", "ref": "test:test_otosenkron.Kanca"},
    # S-201: yalnız kullanım sayacı birikmişse gönderim en çok bu kadar bekler (sn). Sayaçlar her cihazda aynı adlıdır:
    # her gelen değişiklik yeni sayaç commit'i, o da öteki cihazda yeni birleştirme doğurur ve senkron hiç durulmazdı.
    "senkron_sayac_bekle_sn": {"value": 3600, "class": "VARSAYILAN", "ref": "test:test_senkron_dalli.HizliSenkron"},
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
    "senkron_kilit_bayat_sn": {"value": 1800, "class": "VARSAYILAN", "ref": "test:test_otosenkron.Kanca"},
    # --- S-208 iş kademesine göre model seçimi ---
    # Kademe sınırı, modelin çıktı fiyatıdır (USD / 1M token, models.dev): fatura değil ağırlık ölçüsü. 2026-12-29
    # listesinde haiku/luna/flash 3'ün altında, sonnet/sol/helium 7,5-10, opus/carbon 20 ve üstü.
    "model_hafif_usd": {"value": 3.0, "class": "VARSAYILAN", "ref": "test:test_model_secim.Kademe"},
    "model_orta_usd": {"value": 15.0, "class": "VARSAYILAN", "ref": "test:test_model_secim.Kademe"},
    "model_zincir": {"value": 4, "class": "VARSAYILAN", "ref": "test:test_model_secim.Kurulum"},
    # Bundan eski model, daha yeni aday varken kendiliğinden önerilmez.
    "model_taze_gun": {"value": 180, "class": "VARSAYILAN", "ref": "test:test_model_secim.Kurulum"},
    # Tarama model çağırmaz; oturum başında ayrık süreçte en çok bu arayla koşar. Fiyat listesi haftada bir iner.
    "model_tarama_saat": {"value": 24, "class": "VARSAYILAN", "ref": "test:test_model_secim.Tetik"},
    "model_fiyat_gun": {"value": 7, "class": "VARSAYILAN", "ref": "test:test_model_tara.Fiyat"},
    # Aynı öneri en çok bu kadar kez, en az bu arayla sohbette söylenir; sonra yalnız `bellek model`de durur.
    "model_oneri_kez": {"value": 3, "class": "VARSAYILAN", "ref": "test:test_model_secim.Bildirim"},
    "model_oneri_ara_saat": {"value": 72, "class": "VARSAYILAN", "ref": "test:test_model_secim.Bildirim"},
    # Kota: dolu havuzun modeli atlanır; son 14 günün en az üçünde %80'i aşan havuz "sık doluyor" sayılır.
    "model_kota_dolu": {"value": 0.95, "class": "VARSAYILAN", "ref": "test:test_model_secim.Cozum"},
    "model_kota_taze_dk": {"value": 10, "class": "VARSAYILAN", "ref": "test:test_model_secim.AnlikKota"},
    "model_kota_basinc": {"value": 0.80, "class": "VARSAYILAN", "ref": "test:test_model_secim.Oneri"},
    "model_kota_gun": {"value": 14, "class": "VARSAYILAN", "ref": "test:test_model_secim.Oneri"},
    "model_kota_sik": {"value": 3, "class": "VARSAYILAN", "ref": "test:test_model_secim.Oneri"},
    # Ölçüm: bu kadar az adım ve çıktıyla biten devir "kısa iş" sayılır (kaba tahmin; işin zorluğunu ölçmez).
    "model_kisa_adim": {"value": 8, "class": "BASLANGIC", "ref": "PROVISIONAL"},
    "model_kisa_cikti": {"value": 3000, "class": "BASLANGIC", "ref": "PROVISIONAL"},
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
