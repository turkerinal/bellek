# Karar kapısı (S-113)

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

Ajanlar hesaplayabildikleri ölçüyü (maliyet, token, süre) önerip kullanıcının asıl istediğine (görev başarısı,
kalite) gelen ölçülmemiş riski kaçırabilir. Karar kapısı önemli önerileri dört denetimden, en riskli olanları da taze
bağlamlı bir çürütmeden geçirir. Üç parçası var:

- **Tek satırlık tetik** vault'un `AGENTS.md` bloğunda: bir ayarı ya da varsayılanı değiştiren, para ya da kota
  harcayan veya geri alınması zor bir öneri ya da karardan önce `bellek-karar` skill'ini uygula.
- **`bellek-karar` skill'i** (öteki yerleşik skill'lerle kurulur): amaç → ölçülen/varsayılan → ön ölüm → fark etme ve
  geri alma → (yalnız riskli) çürütme → ölçülmemiş riskle başlayan yanıt. Kolay geri alınan küçük adımlar atlanır.
- **`./bellek karar sina`**: amacı, öneriyi ve kanıtı (ajanın kendi gerekçesini ASLA) taze bağlamlı, salt okunur bir
  ajana verir. Ajan öneriyi amaca göre çürütmeye çalışır ve `VERDICT: HOLDS | WEAK | BROKEN` ile biter. Sonuç
  hafızaya episode olarak yazılır (etiket `karar-kapisi`).

```
./bellek karar sina --amac "<amaç>" --oneri "<öneri>" --kanit "<iddia (ölçüldü: nasıl)>" --kanit "<iddia (varsayım)>"
```

Çürütücü varsayılan olarak çağıran CLI'nin yeni bir oturumudur (aynı giriş, aynı model kalitesi); `--to
claude|opencode|agy` ve `--model` başkasını seçer, `prefs.json` içinde `"karar_hakem": {"to": "...", "model": "..."}`
varsayılanı belirler. `bellek devret --mode oku` ile aynı salt okunur ayarlarla çalışır (yazma aracı ve kabuk yok);
zincirleme devir koruması geçerlidir. `--cwd <klasör>` çürütücünün vault dışındaki kanıt dosyalarını okumasını sağlar (varsayılan vault). Çıkış kodu: 0 hüküm alındı, 1 çürütücü çalışmadı ya da hüküm satırı yok,
2 kullanım hatası.

**Ayar dosyası notu (otomatik).** Ajan vault dışında bir ayar dosyasını — ev dizinindeki nokta klasörleri
(`~/.config/…`, `~/.bashrc`) ya da `/etc` altı — düzenleyince kanca o tura dosya başına bir kez (oturumda en çok beş
dosya) kısa bir not ekler: kullanıcı tam olarak bunu mu istedi, neyi kötüleştirebilir, ne ölçüldü, nasıl geri alınır.
Tetikleyici düzenlemenin kendisidir, anahtar sözcük değil; her dilde çalışır. Depodaki proje dosyaları
(`pyproject.toml`, `.env`) ve veri klasörleri (`~/.cache`, `~/.local`) tetiklemez. Kapatmak: `prefs.json` içinde
`"karar_kapisi": false` ya da `BELLEK_KARAR=0`.

**Kapıyı tümden kapatmak.** `prefs.json` içinde `"karar_kapisi": false` varken `./bellek install --refresh` vault'un
`AGENTS.md` bloğundaki tetik satırını da çıkarır ve `bellek-karar` skill'ini kısa bir "kapalı" metniyle değiştirir:
ajan adımları ve `./bellek karar sina`yı kendiliğinden çalıştırmaz. Girdiyi silip yeniden `./bellek install --refresh`
ikisini de geri getirir. `BELLEK_KARAR=0` yalnız notu susturur, dosyalara dokunmaz.

## Fikirlerin kaynağı

| Kaynak | Alınan | Alınmayan |
|---|---|---|
| addyosmani/agent-skills `doubt-driven-development` | çürütmeye yönelik taze bağlamlı inceleyici; gerekçe verilmez | üç tura kadar inceleme |
| obra/superpowers `verification-before-completion`, `brainstorming` | iddiadan önce kanıt; önce amaç | her işte zorunlu skill yükleme |
| mattpocock/skills `grilling` | amaç belirsizse tek tek soru | uzun sorgu döngüleri |
| devils-advocate (notmanas) | ön ölüm, tersine çevirme | önce savun sonra saldır gösterisi |
| affaan-m/ECC `council` | — | üç paralel ses (maliyet; çok ajanlı tartışma tek ajanı tutarlı geçemedi, ICLR 2025 MAD) |

SkillsBench (arXiv 2602.12670): odaklı, özenle hazırlanmış skill'ler işe yarıyor, modelin kendi yazdıkları ortalamada
yaramıyor. Bu skill'i bir ajan yazdı; etkisi varsayılmaz, ölçülür.

## Bilinen sınırlar

- Yalnız metinle verilen önerinin araç olayı yoktur; orada kapı ajanın `AGENTS.md` satırına ve skill'e uymasına
  dayanır. Vault dışındaki oturumlar (global köprü) skill'i görür, satırı görmez.
- Kabuk komutuyla yapılan düzenlemeler (`sed -i`, yönlendirme) dosya düzenlemesi olarak görülmez.
- Çürütme ek bir model koşusudur: kota ve süre harcar (varsayılan zaman aşımı 600 sn).
