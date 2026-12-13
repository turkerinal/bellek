# Büyük kasada hız ölçümü (2026-12-13)

Soru: kasa büyüdükçe günlük komutlar yavaşlıyor mu? Donmuş Türkçe korpus (≈100 kayıt) temel alınarak 10 kat
(1.000 kayıt) ve 50 kat (5.000 kayıt) sentetik kasa üretildi ve komutlar ölçüldü. Araç:
`scripts/perf_buyuk_kasa.py` (deterministik: sabit tohum, sabit saat; motor bu betiği çağırmaz).

```
python3 scripts/perf_buyuk_kasa.py uret /tmp/kasa5k --n 5000
python3 scripts/perf_buyuk_kasa.py olc /tmp/kasa5k --tekrar 5 --cikti /tmp/cikti
```

Kayıt karışımı: %55 olgu, %15 iş (açık/bekleyen/kapalı, yarısı vadeli), %10 süpersede zinciri (aynı
entity/attribute 3-6 sürüm), %10 oturum özeti, %5 tercih, %5 ders; dört kapsam. Ölçüm alt süreçle yapılır
(Python açılışı dahil), 5 tekrarın medyanı. Vektör, güncelleme denetimi, sistem taraması ve küresel köprü kapalı.

## Sonuç (5.000 kayıt, saniye, önce → sonra)

| komut | önce | sonra |
|---|---|---|
| `recall` (açık sorgu) | 0,45 | 0,20 |
| `recall --strict` | 0,42 | 0,23 |
| `card` | 0,45 | 0,28 |
| oturum başı kancası | 0,44 | 0,24 |
| istem kancası | 0,19 | 0,19 |
| `sync` (tek dal, değişiklik yok) | 0,43 | 0,24 |
| `doctor` | 1,85 | 1,59 |
| `show`, `recap`, `task list` | 0,09-0,26 | aynı |
| 5.000 kaydı tek süreçte yazmak | 113,6 | 56,7 |

Dallı kip (`cihazlar.mod = dalli`, yönetici + bir uydu, uydudan 300 yeni kayıt): yöneticinin birleştiren ilk
senkronu 2,34 → 2,12 sn, değişikliksiz ikinci senkron 0,72 → 0,46 sn.

1.000 kayıtta bütün komutlar 0,6 sn'nin altındadır (`doctor` 0,62 → 0,54); büyüme kabaca doğrusal.

## Bulunan yavaş yerler ve düzeltmeler (sonuç değişmeden)

1. **Her okuma komutunda indeks taraması** (`index.catch_up`): her not için `Path.resolve()` (yol bileşeni başına
   lstat) ve `Path.relative_to()` (Python 3.12+ her çağrıda `parents` dizisini kurar) çağrılıyordu; arama,
   kart, kanca ve senkronun yarısı buydu. Kök ve `notes/` bir kez çözülür, göreli yol dize önekiyle alınır
   (`index.rel_posix`, `index._disk_rels`). Sembolik bağlı dosya ya da ara dizin eskisi gibi tek tek çözülür.
2. **`doctor` not döngüsü**: aynı `relative_to` maliyeti; aynı yardımcıya geçti.
3. **Yazımda benzerlik denetimi O(n²)** (`similar.nearest`): her yazım bütün aktif kayıtları Python'a çekip
   her birinin terimlerini yeniden hesaplıyordu. Grup (scope+kind+agent) SQL'de süzülür; terim kümeleri süreç
   içinde önbelleklenir (`similar._kume`). Türkçe katlamaya (`textnorm._fold_tr_hesap`) ASCII hızlı yolu eklendi:
   katlanmış metin ASCII ve küçük harfse süzgeç ve NFC bir şey değiştirmez.

Eşdeğerlik: `tests/test_perf_esdegerlik.py` hızlı yolları eski uygulamayla karşılaştırır (korpus metinleri,
sembolik bağlı dosya/dizin, 3.000 rastgele Unicode dizesi, korpustaki her kayıt için `nearest`). Ölçüm koşusunda
eski ve yeni motorun bütün komut çıktıları bayt bayt aynıydı; aynı tohumla üretilen 5.000 notun ve günlüklerin
SHA-256 özetleri aynıydı. Arama sıralaması ve terim üretimi değişmedi (terim parmak izi aynı; indeks yeniden
kurulmaz).

## Kalan yavaş yerler (dokunulmadı)

- `doctor`daki gizlilik taraması (`gizlilik.push_check`, ≈1 sn): izlenen her blob sır desenleriyle taranır.
  Güvenlik denetimi olduğu için kısaltılmadı.
- Dallı senkronda korumalı günlük denetimi (`vcs._dated_row_problem`): her köken satırı için not okunup
  özetlenir ve aynı senkronda birkaç kez yapılır (≈1,6 sn). Önbellek değişmezlik güvencesini zayıflatabileceği
  için bu turda değiştirilmedi; sonraki adayı budur. Görünüm üretimi (`_gorunumleri_uret`, ≈1,1 sn) ikinci aday.
