# Holdout v5 — kör hakem seti (2026-12-03)

v2/v3 yöntemi: iki ayrı kör yazar (DeepSeek v4.1 flash, iki ayrı sağlayıcı hesabı), yalıtılmış klasörde; motor kodunu,
önceki setleri ve v4 sonuçlarını görmediler.
- Yazar A: `corpus.json` — 112 not, 3 proje (gen-harita, atlas-kutu, rota-defteri), 8 eski/yeni çifti, yazma anı
  eşanlam etiketleri (`tags`).
- Yazar B: `cases.json` — 100 vaka, 9 bant (v3/v4 ile aynı sayılar); korpusu yalnız ETİKETSİZ
  (`corpus-etiketsiz.json`) gördü.

Mekanik denetim (vakalar değiştirilmedi): 3 paraphrase vakası notla yalnız işlev sözcüğü paylaşıyor
(e047 "kendisine", e057 "kadar", e061 "üzerinden").

**Rol:** v5 HAKEM kümesidir. 2026-12-03 iyileştirme deneylerinde (belge zenginleştirme, kapsamlı sorgu, CLI tek terim
kapısı, yeniden sıralayıcı, büyük gömme modeli) bütün ayarlar v2/v3/v4'te seçilir; v5 yalnız seçilen adaylarla bir
kez koşulur. **Körlük beyanı:** v5 vakalarına ve başarısızlıklarına ayar sırasında bakılmadı. Bakılırsa burada
yazılmalıdır.

**Hakem sonucu (2026-12-03, tek koşu, adaylar gomme-deneyi `5df00c8`):** birincil aday (gemma-fp32 + kapsam +
r_idf 0,90) reddedildi: kanca recall@5 0,77 (canlı 0,77), abstention 0,5→0,3. Yalnız ucuz değişiklik (CLI kapsamlı
sorgu + r_idf 0,90) v5'te CLI recall@5 0,77 (aynı), alakasız 265→213, MRR 0,622→0,663; proje sahibi kararıyla
0.49.1'de canlıya alındı (S-112). Artık v5 de kullanılmış sayılır; sonraki bağımsız ölçüm yeni kümeyle (v6) yapılır.
