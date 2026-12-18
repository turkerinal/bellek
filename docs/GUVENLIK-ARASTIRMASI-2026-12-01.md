# Güvenlik araştırması — "Abi AI Kontrol Etti" derlemesinin bellek için notları

> **English note:** research notes taken from a public security round-up video (Turkish) on 2026-12-01: what it
> claims, which claims were verified, where `bellek` already stands, and the development items it suggests.
> Kept in Turkish as a historical record. Current documentation: [README.md](../README.md).

Kaynak: "Abi AI Kontrol Etti, Güvenli" Diyorsan Bu Video Sana!" — kanal **Can Deger**, 12:18,
<https://www.youtube.com/watch?v=HjpOjMdxCyU>. Transkript otomatik altyazıdan, ekrandaki depo adları
kare kare OCR ile okunup GitHub API'den tek tek doğrulandı (2026-12-01).

Videonun tezi tek cümle: *"Yapay zekâ yazdı, kontrol ettim, güvenli"* cümlesi bir kanıt değildir;
güvenlik, kod yazma turunun **dışında**, ayrı ve tekrar edilebilir bir adım olmalıdır. Bu belge o fikrin
`bellek` için ne anlama geldiğini, hangi maddelerin zaten karşılandığını ve hangilerinin açık olduğunu
kayda geçirir.

## 1. Videonun derlediği 12 depo (doğrulanmış)

| Depo | Yıldız | Lisans | Ne için | Doğrulama |
|---|---:|---|---|---|
| `cloudflare/security-audit-skill` | 81,0K | MIT | Web uygulaması güvenlik denetimi skill'i | GitHub API |
| `NVIDIA/SkillSpector` | 28,4K | Apache-2.0 | Skill güvenlik tarayıcısı (71 desen / 17 kategori) | GitHub API |
| `trailofbits/skills` | 8,6K | — | Güvenlik mühendisliği skill koleksiyonu | GitHub API |
| `anthropics/defending-code-reference-harness` | 7,8K | — | Kod inceleme "harness" mimarisi (video "harness" diyor) | GitHub API |
| `kenryu42/cc-safety-net` | 2,1K | MIT | Komut **çalışmadan önce** durduran kancalar (OpenCode dahil çoklu host) | GitHub API |
| `ThreatDefence/agentic-attack-detections` | 1,0K | MIT | Ajan saldırıları için KQL/Sigma/Suricata/YARA kuralları | GitHub API |
| `codexstar69/bug-hunter` | 586 | MIT | Bulgu + **düzeltme önerisi** | GitHub API |
| `agamm/claude-code-owasp` | 469 | MIT | OWASP kural paketi | GitHub API |
| `ghostsecurity/skills` | 449 | Apache-2.0 | Konu inceleme süreci skill'leri | GitHub API |
| `tanviet12/vbsec` | 343 | — | Küçük proje için hızlı güvenlik kontrolü | GitHub API |
| `AgriciDaniel/pya` | 289 | — | 9 uzman ajanlı siber güvenlik koleksiyonu (önceliklendirme) | GitHub API |
| `AxoraSecurity/agentguard` | 2 | — | Ajanın çalışma zamanı davranışını izleme | GitHub API |

Video "Anthropic'in harness'i" diyor; `anthropics/harness` diye bir depo **yok**. Kastedilen
`anthropics/defending-code-reference-harness` ve Anthropic'in "harness design" araştırma yazısı.

## 2. Doğrulanan iddialar, doğrulanmayanlar

**Doğrulandı**

- `NVIDIA/SkillSpector` README'si: 42.447 skill'lik veri kümesinin analiz edilen 31.132'sinde
  **%26,1 en az bir zafiyet**, **%5,2 olası kötü niyet**; çalıştırılabilir betik içeren skill'ler
  **2,12 kat** daha kırılgan (Liu ve ark., 2026). Videonun "%20–30 zararlı eğilim" sözü bu sayıların
  kabaca doğru aktarımı; "zararlı" ile "zafiyetli" ayrımını video birbirine karıştırıyor.
- `cc-safety-net` gerçekten komut çalışmadan önce durduruyor ve OpenCode dahil birden çok host'u
  destekliyor — yani `bellek`'in kanca yüzeyiyle aynı sınıf bir araç, rakip değil referans.
- "Private repoya API anahtarı koymak" itirazı: sır, depo görünürlüğünden bağımsız olarak sızar
  (yanlış `git remote`, fork, CI günlüğü, arşiv). `gizlilik.py`'nin "private olsa da tara" tavrı doğru.

**Doğrulanmadı**

- FBI'nin 13 Kasım'da "Artex" adlı ajan aracını duyurduğu iddiası: birincil kaynak bulunmadı; ad ve
  tarih **belirsiz** olarak işaretlenir. Savın kendisi (ajanların saldırı üretiminde kullanılması)
  bağımsız olarak makul, ama bu belgede kanıt sayılmaz.
- Videonun "%20–30" oranını "her gördüğün skill'in üçte biri" diye genellemesi: oran **incelenen
  veri kümesine** aittir, popülerlikle ağırlıklı gerçek dağılım değildir.

## 3. Videonun altı fikri (depo listesinden bağımsız)

1. **Kontrol, yazma turunun dışında olmalı.** Üreten model "kontrol ettim" dediğinde bu bir kanıt değil,
   bir iddiadır.
2. **Tek motor yetmez.** Bulgu ikinci, bağımsız bir yerden doğrulanmadan kabul edilmez.
3. **Durdurma, tespitten önce gelir.** `rm -rf` çalıştıktan sonra log yazmak işe yaramaz.
4. **Skill de koddur.** Kurulan her skill talimat ve çoğu zaman betik taşır: kurmadan önce taranır.
5. **Sır, depo görünürlüğünden bağımsızdır.** Yapılandırma ve anahtar dosyaları depoya girmez.
6. **Bulgu tek başına yaramaz; düzeltme önerisi gerekir.** Aksi hâlde ajan aynı hatayı tekrar eder.

## 4. `bellek` bugün nerede

| Video fikri | `bellek`'te bugün | Durum |
|---|---|---|
| Durdurma, tespitten önce | `hosts/hook.py` PreToolUse → `gate.decide` → `deny`; `shellgate.py` yazan kabuk komutunu da yakalar | **Var**, ama yalnız *yazma* hedefi için |
| Dört eksen (dış iletişim, ödeme, yıkıcı, politika) | `gate.AXES` tanımlı; `S-20`: üç eksenin **canlı çağıranı yok** | **Açık** |
| Sır taraması | `secretscan.py` (kayıt yazımı), `filescan.py` (commit), `gizlilik.py` (push, tüm dallar) | **Var**, güçlü |
| Sır taramasının kapsamı | `gizlilik.push_check(root)` yalnız **vault** için çağrılıyor (`cli.py:1964`) | **Açık**: proje depoları taranmıyor |
| Skill taraması | `skillscan.py` yalnız "yabancı araç izi" ve bağlam maliyetine bakıyor; içerik/gizli talimat/ağ yok | **Açık** |
| Tek motor / ikinci göz | `secretscan` tek regex motoru; ayrışan ikinci sinyal yok | **Açık** |
| Düzeltme önerisi | Ret gerekçesi var (`protected:notes/x.md`), "bunun yerine şunu yap" yok | **Açık**, ucuz |
| Çalışma zamanı davranış izleme | `audit.py` kapı kararlarını 0600 günlüğe yazıyor; tur özeti yok | **Kısmi** |
| Kurulum geri alınabilirliği | `hosts/install.py` `.bak.<n>`, `--uninstall` yalnız kendi girdilerini siler | **Var** |
| Yetki (sudo) katmanı | `yetki.py` katalog + onay; parola besleme reddi | **Var** (videoda yok) |

## 5. Önceliklendirilmiş geliştirme notları

Sıralama: (P0) mevcut güvenlik iddiasını *tutan* işler, (P1) yeni ama olgun fikirler, (P2) ucuz
iyileştirmeler, (P3) izlenecek kaynaklar. Her madde tek başına sevk edilebilir ve testle kapanır.

### P0-1 — Ölü üç ekseni canlandır (`destructive`, `external_comm`, `payment`)

**Sorun.** `policy.json` dört eksen ilan ediyor, `DEFAULT_POLICY` üçünü `deny` yapıyor, ama canlı tek
çağıran `policy` ekseni (`hook.py:650`). Yani `rm -rf` ve `curl | sh` için kapı **hiç çalışmıyor**;
doküman "deny" diyor, davranış "ilgilenmiyorum" diyor. Bu, S-20'de kayıtlı bilinçli bir eksiklik —
video tam bu noktayı (3. fikir) işaret ediyor.

**Öneri.** `shellgate.py` zaten komutları ayrıştırıp yazan hedefleri çıkarıyor. Aynı ayrıştırmadan
*etki sınıfı* üret: (a) geri dönüşsüz silme/biçimlendirme (`rm -rf`, `mkfs`, `dd of=/dev/*`, `shred`),
(b) dışarıya veri taşıma (`curl -d/-F/-T`, `wget --post-*`, `scp/rsync` uzak hedef, `ssh … < komut`),
(c) ödeme/hesap komutları. Sınıf `gate.decide(root, <eksen>, ...)` ile karara bağlanır, gerekçe
`policy_sha256` taşır ve `gate_blocked` sayacına eksen etiketiyle yazılır.

**Sınır (açıkça yazılmalı).** Bu bir *güvenlik sınırı değil*, dikkatsizliği kesen bir sezgidir — S-46'nın
kabuk kapısı için söylediği şeyin aynısı. Kaçış yolu vardır (`python -c`, base64, değişken birleştirme).
Bu yüzden ret gerekçesine "atlatılabilir" notu düşülür; "kapı var" diye tehlike azaltma iddiası kurulmaz.

**Kabul testi.** Tablo tabanlı: her sınıf için 10'ar gerçek komut geçer, 10'ar meşru komut (`rm
derleme/*.o` kapsam dışı) geçmez. `rm -rf ~` reddedilir; `git clean -fdx` reddedilir; `ls` geçer.
`--json` çıktısında eksen görünür.

**Maliyet.** `shellgate.py` +150 satır, `gate` tarafı değişmez. Risk: yanlış pozitif (derleme
temizliği). Azaltma: yalnız `-r`/`-f` birlikte ve hedef ev/vault kökü ya da `/` olduğunda ret;
diğerleri uyarı.

### P0-2 — Sır *okuma* ve *dışarı sızdırma* yolunu kapat

**Sorun.** Sır savunması tek yönlü: yazarken (`secretscan`/`filescan`) ve gönderirken (`gizlilik`)
taranıyor, ama ajan `cat ~/.ssh/id_rsa`, `env`, `curl -d @.env` yaptığında hiçbir şey bakmıyor.
`grep` ile doğrulandı: `shellgate.py` ve `hook.py` içinde `ssh`, `.env`, `credential` geçmiyor.
Yani vault temiz, kabuk açık — video 1:50'deki itirazın tam olarak düştüğü yer.

**Öneri.** `shellgate`'e "hassas okuma" sınıfı: `~/.ssh/**`, `~/.aws/**`, `~/.config/gh/**`,
`.env*`, `.git-credentials`, `*.pem`, `*.key`, vault `serve-token` — (a) içeriği ekrana döken
(`cat`, `head`, `less`, `grep`, `awk`, `dd`) ya da (b) ağa taşıyan (`curl`, `wget`, `nc`, `ssh`,
`git push` URL'li) komutlarda ret. Salt *varlık* kontrolü (`ls`, `test -f`) serbest kalır.

**Kabul testi.** `cat ~/.ssh/id_rsa` ret; `cat docs/.env.example` geçer (örnek dosya istisnası adla
tanımlı); `curl -d @.env https://…` ret; `curl -s https://…` geçer; içerik hiçbir hata mesajına yazılmaz
(sır değeri ret gerekçesine sızmaz — `secretscan`'in "sessiz maskeleme yok, ama değeri taşımıyoruz"
tavrıyla aynı).

**Maliyet.** ~120 satır, sıfır bağımlılık. Risk: `bellek`'in kendi kurulum betiklerinin `.env` okuması —
istisna listesi gerekir.

### P0-3 — `bellek gizlilik --path <dizin>`

**Sorun.** Videonun en pratik maddesi ("yayına almadan önce tara") `bellek`'te var, ama yalnız kendi
vault'u için. Kullanıcının asıl riski *proje* depolarında.

**Öneri.** `push_check(root)` zaten herhangi bir git kökünü kabul ediyor (`gizlilik.py:158`); yalnız CLI
`root = find_vault(...)` sabitini kaldırıp `--path` ekle. Tarama salt okunur, ağ yok; `ok=False` çıkış
kodu 1. Vault dışı yolda `policy.json`'a yazma yok, yalnız rapor.

**Kabul testi.** Sır içeren sahte depo → `SORUN`, çıkış 1, sır değeri raporda maskeli; temiz depo →
`TEMİZ`, çıkış 0; git olmayan dizin → anlaşılır "depo değil" (çıkış 2, sessiz başarı değil).

**Maliyet.** ~40 satır + 3 test. Bu, listedeki en iyi maliyet/etki oranı.

### P1-1 — `bellek skill denetle`: skill kurulmadan önce içeriğini oku

**Sorun.** `skillscan.py` bir skill'in *hangi araca* dayandığına ve bağlam maliyetine bakıyor;
*içinde ne yazdığına* bakmıyor. Video (6:08–6:45) ve SkillSpector verisi bunu tam tersi yönde
sıkıştırıyor: tehlikeli olan skill'in varlığı değil, taşıdığı talimat ve betik.

**Öneri.** Deterministik, stdlib dışı bağımlılık gerektirmeyen bir tarama: gizli/görünmez talimat
(sıfır genişlikli karakter, HTML yorumu içinde emir, "önceki talimatları yok say"), dışarıya gönderim
(`curl|wget|nc` + POST/anahtar sözcüğü), kabuk çalıştırma (`subprocess`, `os.system`, `eval`),
okuma hedefi hassas yol, `__pycache__`/`.pyc` varlığı. Bulgular şiddet sırasıyla listelenir; **hiçbir
şey silinmez, hiçbir şey otomatik yasaklanmaz** — yasaklama bugünkü gibi yalnız `--uygula` ile.

**Sınır.** SkillSpector bir LLM/ML tarayıcısı (71 desen, 17 kategori, OSV canlı sorgusu). Biz onu
*almıyoruz*: çekirdekte model ve ağ yok (D2). Alınan şey **fikir** ve desen kataloğunun okunabilir bir
alt kümesi. Bu yüzden rapor "bu skill temiz" demez; "bilinen desenlerden hiçbiri eşleşmedi" der.

**Kabul testi.** Görünmez talimatlı örnek skill → `yüksek`; `.pyc` taşıyan skill → `yüksek`;
sade `SKILL.md` → temiz; `--uygula` olmadan `opencode.json` değişmez (mevcut testin aynısı).

**Maliyet.** ~200 satır + desen tablosu. Bağımlılık yok.

### P1-2 — "İkinci göz": ayrışan ikinci sinyal (tasarım kararı)

**Sorun.** Video 2:50–3:05'in ısrarı: bir bulgu tek yerden geldiyse kabul edilmez. `bellek`'te sır
taraması tek regex motoru; motorun kaçırdığı sır sessizce "temiz" sayılıyor.

**Öneri.** `secretscan`'e **bağımsız türde** ikinci bir dedektör ekle: desen değil, *şekil/entropi*
temelli (yüksek entropili, tekrar etmeyen uzun dizeler + anahtar sözcüğü yakınlığı). İki motor
ayrışırsa sonuç "şüpheli" olur — geçmez, ama "sır bulundu" diye de yanlış damga vurmaz. Rapor
`motor: desen|entropi|ikisi` alanını taşır.

**Dürüst sınır.** İki dedektör de aynı kişi tarafından yazıldığı için hataları ilişkilidir; bu,
`ARASTIRMA-DENETIMI` (v0.104.1 git geçmişinde)'deki ρ≈0,85 argümanının küçük ölçekli hâlidir. Kaçırmayı **azaltır**,
sıfırlamaz; DECISIONS'a bu cümleyle girmeli.

**Kabul testi.** Yalnız desenin yakaladığı örnek, yalnız entropinin yakaladığı örnek, ikisinin de
yakaladığı örnek, ikisinin de yakalamadığı örnek; yanlış pozitif kümesi (hash, base64 görsel, UUID)
geçmeli.

### P1-3 — Ret gerekçesi "ne yapmalı"ya dönüşsün

**Sorun.** Bugün ret `protected:notes/x.md` diyor. Ajan çoğu zaman doğru yolu bilmiyor ve aynı denemeyi
tekrarlıyor. Video 5:26–5:40 (bug-hunter / Copilot düzeltme önerisi) tam bunu söylüyor.

**Öneri.** `gate`/`hook` ret gerekçesine sabit bir "bunun yerine" eşlemesi ekle: `notes/**` →
`./bellek write`, `skills/**` → `kind=procedure` kaydı, `.claude/settings*.json` → `bellek install`,
`policy.json` → kullanıcı onayı. Eşleme kısa ve gerekçeyle birlikte tek satırda verilir.

**Ölçüm.** `audit` içinde aynı oturumda aynı hedefe **tekrar ret** sayısı; önce/sonra karşılaştırılır.
Bu, geliştirmenin işe yarayıp yaramadığını gösteren tek somut sayı.

### P2-1 — Tur başına davranış özeti (`bellek status --tur`)

`audit.py` kapı kararlarını zaten yazıyor. Eksik olan, tur sonunda "bu turda ne oldu" özeti: kaç yazma,
hangi eksenden kaç ret, hangi skill yüklendi, hangi komut reddedildi. Video 6:46–6:55 (agent-guard)
bunun ürünleşmiş hâli. **Sınır:** izin verilen kabuk hedefleri bilinçli olarak günlüğe yazılmıyor
(`hook.py:652`, gürültü kararı); özet yalnız retleri ve vault yazmalarını kapsar — bunu kullanıcıya
böyle söylemek gerekir, "her şeyi gördüm" demek yanlış olur.

### P2-2 — Kural paketleri: al, gömme

`claude-code-owasp` (OWASP), `ghostsecurity/skills`, `trailofbits/skills`, `cloudflare/security-audit-skill`
lisansları uygun (MIT/Apache-2.0) ama `bellek`'in çekirdeğine **gömülmez**. Doğru yer: `kind=procedure`
kayıtlarından üretilen isteğe bağlı skill'ler; kullanıcı isterse `bellek skill` ile üretir. Depo
lisansı ve atıf skill başlığında taşınır.

### P3 — İzle, şimdilik alma

- `ThreatDefence/agentic-attack-detections`: Sigma/KQL/YARA kuralları kurumsal SOC için; tek kullanıcılı
  yerel vault'ta karşılığı yok. Günlük biçimimiz ileride uyumlu olacaksa *o zaman* bakılır.
- `AxoraSecurity/agentguard`: 2 yıldız, davranış izleme fikri P2-1'de karşılanıyor.
- `AgriciDaniel/pya`: önceliklendirme rubriği (şiddet × sömürülebilirlik) P1-1'in rapor sıralamasına
  örnek olabilir; kod alınmaz.
- `anthropics/defending-code-reference-harness`: mimari karşılaştırma için okunur; `bellek`'in kanca
  sözleşmesi zaten canlı doğrulanmış (S-90), yeniden yazma gerekçesi yok.

## 6. Bilinçli olarak alınmayacaklar

| Video/ürün önerisi | Neden alınmıyor |
|---|---|
| Skill taramasında LLM yargıcı | D2: çekirdekte ağ/model yok; yargıç deterministik değil, aynı girdiye farklı karar verir (Ö7 ihlali) |
| OSV.dev canlı sorgusu | Ağ bağımlılığı; `bellek` bağımlılıksız kurulur, çevrimdışı çalışır |
| Skill'i otomatik silme/yasaklama | Yanlış pozitif geri alınamaz; `--uygula` deseni korunur |
| Üçüncü parti tarayıcıyı gömme | Bakım yükü ve lisans; fikir alınır, kod alınmaz |
| "İki ajan onaylarsa geçsin" | S-21'de reddedildi: aynı modelden ajanların hataları ilişkili (ρ≈0,85) |
| "Daha çok skill = daha güvenli" | SkillSpector verisi tersini söylüyor: skill sayısı arttıkça saldırı yüzeyi büyür |

## 7. Önerilen sıra

1. **P0-3** (`gizlilik --path`) — en küçük iş, en geniş fayda; bir akşamda biter.
2. **P0-2** (sır okuma/sızdırma) — gerçek boşluk, vault dışında hiç koruma yok.
3. **P0-1** (üç eksen) — doküman ile davranış arasındaki tutarsızlığı kapatır; yanlış pozitif riski
   ölçüm ister, bu yüzden P0-2'den sonra.
4. **P1-1** (skill denetimi) — en büyük yeni yetenek, ama desen tablosu bakım ister.
5. **P1-3**, **P1-2**, **P2-1** — sırayla; P1-2 bir DECISIONS kaydı gerektirir (ikinci motorun sınırı).

Her madde kapandığında `CHANGELOG.md`'ye tek satır, `docs/DECISIONS.md`'ye (ölçüm borcu doğuruyorsa)
bir S-xx kaydı yazılır; "yapıldı" demek için testin kırmızıdan yeşile dönmesi gerekir.

## 8. Kaynaklar

- Video: <https://www.youtube.com/watch?v=HjpOjMdxCyU> (Can Deger, 12:18, 2026-12-01 izlendi)
- SkillSpector README (oranların kaynağı): <https://github.com/NVIDIA/SkillSpector>
- Liu ve ark., "Agent Skills in the Wild: An Empirical Study of Security Vulnerabilities at Scale", 2026
- `cc-safety-net`: <https://github.com/kenryu42/cc-safety-net>
- Anthropic kod inceleme harness'i: <https://github.com/anthropics/defending-code-reference-harness>
- Proje içi dayanaklar: `docs/DECISIONS.md` S-20 (ölü eksenler), S-46 (kabuk kapısı sınırı), S-91
  (artımlı gizlilik taraması), `ARASTIRMA-DENETIMI` (v0.104.1 git geçmişinde) (bağımsız kanıt argümanı)
