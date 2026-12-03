# Holdout v2 — kör değerlendirme seti (2026-11-17, S-76)

İki ayrı kör yazar (DeepSeek v4.1 flash, iki ayrı hesap; motor kodunu, fixture'ı ve holdout v1'i görmediler):
- Yazar A: `corpus.json` — 110 not, 3 proje, 8 eski/yeni çifti, 11 ders, 10 görev; her notta yazma anı
  eşanlam etiketleri (`tags`, AGENTS.md'deki "2-5 eşanlam --tag" talimatıyla).
- Yazar B: `cases.json` — 100 vaka, 9 bant; korpusu yalnız ETİKETSİZ (`corpus-etiketsiz.json`) gördü,
  sorgular etiketlerden sızmaz.

Mekanik denetim (vakalar değiştirilmedi): 2 paraphrase vakası notla "önce" sözcüğünü paylaşıyor, 1 abstention
vakası korpusta geçen "kur" kökünü içeriyor.

**Körlük beyanı:** ilk koşumdan sonra motor yazarı paraphrase DIŞINDAKİ kanca (strict) ıskalarına baktı (12 vaka:
v010 v011 v013 v014 v016 v026 v029 v074 v077 v083 v085 v088) ve iki genel kapı değişikliğini ölçtü; ikisi de
reddedildi, motor değişmedi (DECISIONS S-77). Bu bantlar için set artık tam kör değildir; paraphrase vakalarına
bakılmadı. Sonraki tarafsız ölçüm v3 ister.

İlk koşum (bellek 0.25.2 / avenoxbeyin V3, aynı puanlama, `kiyas/holdout_iki_motor.py`):

| Korpus | bellek kanca | bellek CLI | avenox kanca | avenox CLI | paraphrase (bellek kanca / CLI) |
|---|---|---|---|---|---|
| etiketli | 0,59 | 0,71 | 0,59 | 0,72 | 0,03 / 0,20 |
| etiketsiz | 0,54 | 0,64 | 0,55 | 0,65 | 0,00 / 0,03 |

    python3 scripts/fixture_run.py --no-manifest --corpus tests/holdout2/corpus.json --cases tests/holdout2/cases.json
