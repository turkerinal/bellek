# Denetim — kendi notlarımı yedi bakış açısıyla yeniden okudum

> **English note:** an audit of my own two research notes (2026-12-01). Six numbers were wrong, three
> conclusions changed, and one structural finding reorders the plan: the host's *read* tool is deliberately
> left open, so "block reading secrets in the shell" is theatre unless the boundary is drawn at *sending out*.
> Kept in Turkish as a historical record. Current documentation: [README.md](../README.md).

Denetlenen belgeler: `docs/GUVENLIK-ARASTIRMASI-2026-12-01.md` (birinci geçiş) ve
`docs/INCELEME-2026-12-01-guvenlik-ve-gelistirme.md` (ikinci geçiş). Yöntem: her sayıyı yeniden ölçtüm,
her iddiayı koddan ya da çalıştırarak sınadım, sonra aynı plana yedi ayrı rolden baktım.

---

## 0. Özet — ne değişti

| Sonuç | Önce | Denetimden sonra |
|---|---|---|
| Sır koruması nereye konur | `shellgate`'e "hassas okuma" sınıfı | **Yanlış hedef.** Ana ajan okuma aracıyla (`Read`) zaten okuyabiliyor; kapı yalnız yazma ve kabuğu görüyor. Sınır **dışarı gönderme** olmalı |
| Üç eksen nasıl canlanır | "`deny` zaten yazılı, çağıran ekle" | **Yeni politika kural türü gerekir** (`classified`); bugünkü `deny` ekseni bütün kabuğu reddeder |
| P0-1 ve P0-2 ayrı iş mi | Ayrı iki madde | **Aynı iş**: aynı komut ayrıştırıcısını iki kez yazmamak için tek birim |
| Sıralama | `gizlilik --path` → sır → skill → eksen | `gizlilik --path` → **dışarı gönderme sınırı** → MCP/git gönderim boşluğu → skill → eksen |
| Sayılar | 47/59/26 kural, 18 host | 46/53/21 kural, **16** host (iki projede de) |

Yeni ve en önemli tek bulgu **N-1** (§4): `hook.py` yalnız yazma araçlarını ve kabuğu kapıya sokuyor; salt
okunur `Read` aracı **bilerek açık**. Bu yüzden kabukta `cat ~/.ssh/id_rsa`'yı durdurmak, aynı sırrı bir araç
çağrısıyla okumayı engellemiyor. Korumayı okumaya değil **çıkışa** koymak gerekir.

---

## 1. Ölçüm — bu sefer ayrıştırıcıyla

Önceki belgedeki sayıları `grep -c` ile almıştım; biçime bağlı olduğu için yanlış çıktı. Bu sefer JSON
ayrıştırıcısı ve `grep -oE` ile saydım. Kendi vault günlüğü (20 gün, 2026-11-12 → 2026-12-01):

| Ölçüm | Değer |
|---|---|
| Günlük satırı | 4831 |
| Kapı olayı (`op=gate`) | 3971 |
| Bunlardan kabuk (`Bash`/`shell`) | **56** (20 günde ≈ 2,8/gün) |
| Yazma/düzenleme araçları (`Edit`/`Write`/`write_file`/`edit_file`…) | 3915 |
| Ret | **75** — hepsi `protected:…`, yani yalnız `policy` ekseninden |
| Başka eksenden ret | 0 |

Üç sonuç:

1. **Diğer üç eksen sahada hiç çalışmıyor** — bu artık koddan çıkarım değil, ölçüm. 20 günde tek bir
   `destructive`/`external_comm`/`payment` kararı yok.
2. **Kabuk kapısı günde ~3 komut görüyor.** Yeni bir sınıflandırıcının koşma maliyeti ihmal edilebilir;
   ama kapsamı da dar. Ajanın asıl kanalı düzenleme araçları.
3. **Retlerin çoğu sınama** (`izin-testi`, `kapi-sinama`) — yani gerçek iş akışında yanlış pozitif baskısı
   düşük. Gölge kip ölçümü için iyi haber, ama örneklem küçük: 75 retten kaçı gerçek engel, ayırt edilemiyor
   çünkü **günlükte komut metni yok** (bkz. N-4).

---

## 2. Yanlış olan sayılar ve cümleler (düzeltildi)

| Yer | Yazdığım | Doğrusu | Nasıl buldum |
|---|---|---|---|
| İnceleme 1.1 | 47 sır kuralı | **46** | `grep -oE "id: '[^']+'"` |
| İnceleme 1.1 | 59 etiket | **53** | `grep -cE "label: '"` |
| İnceleme 1.1 | 26 dosya uzantısı | **21** | dizi aralığını ayrıştırarak |
| İnceleme 2.2, 3 | "18 host" (cc-safety-net ve Superpowers) | **16** | `src/hosts/*/` eksi `detect/hook/install/templates`; README'de 16 kurulum başlığı |
| Güvenlik notu 4, P0-3 | "CLI kısmi taramayı göstermiyor" | **Yanlış**: `cmd_gizlilik` "KISMİ: tarama tavanı aşıldı" yazıyor ve çıkış 2 veriyor | `cli.py:1978-1997` |
| İnceleme 0 | "`op":"gate"` günlükte 0 olay" (ara ölçüm) | 3971 | JSON'da boşluk var: `"op": "gate"`. Ham `grep` bu yüzden sıfır dedi |

Son satır bir ders: **ölçümü biçime bağlı aramayla değil ayrıştırıcıyla yap.** O hatayı düzeltmesem
"kapı hiç çalışmıyor" diye yanlış bir sonuç yazacaktım.

---

## 3. Yedi bakış açısı

### 3.1 Güvenlik mühendisi — sınır nerede?

Planımın zayıf yeri: "sırrı okumayı engelle" dedim, ama tehdit modelini yazmadım. Yazınca tablo değişiyor.

- Ajanın sırrı **okuması** tek başına bir olay değil; işini yapmak için dosya okur.
- Felaket, sırrın **makineden çıkması**: dışarı gönderim, public depoya push, e-posta, tarayıcı formu.
- Okuma yasağı bu yüzden yanlış yerde bir bariyer: hem atlatılabilir (N-1), hem meşru işi keser.

**Doğru sınır:** çıkış. Bu, `external_comm` ekseninin gerçek tanımıdır ve üç kanalı vardır:
kabuk (`curl -d`, `scp`, `nc`), MCP araçları (`send_message`, `create_gist`, `upload`), git (`push`).

Bir de ikinci sınır: **public depoya sırla push**. Vault için `gizlilik` var (S-91), proje için yok.

### 3.2 Saldırgan / atlatma denetçisi — planım kaç adımda düşer?

| Atlatma | Planım durdurur mu |
|---|---|
| `Read` aracıyla `~/.ssh/id_rsa` | **Hayır** — araç kapıya hiç girmiyor (N-1) |
| `python3 -c "open(os.path.expanduser('~/.ssh/id_rsa')).read()"` | Kabuk sınıflandırıcısı görürse evet; 5. biçimde hayır |
| `gmail_send_message` ile sır gönderme | **Hayır** — MCP adı "send" kökü listede değil (N-2) |
| Tarayıcı panelinde forma yazıp gönderme | **Hayır** — kapsam dışı, kapatılamaz |
| `git push` ile public depoya | **Hayır** (proje tarafı) |
| Dosyayı `notes/` dışına kopyalayıp sonra okuma | Kısmen: kopyalama yazma sayılır |

Yani vaat "kapı var" değil, "**en olası üç kanalı kapatır, dördüncüsünü kapatamaz**" olmalı. Bu cümle
`docs/`a yazılmazsa, ileride "kapı var, güvendeyiz" sanılır — S-46'nın tam olarak uyardığı şey.

### 3.3 Bakımcı — beş yıl tek geliştirici

`cc-safety-net`'in sır koruması **3522 satır** ve 74 yıkıcı kural; arkasında bir ekip ve test korpusu var.
Onu örnek alıp "74 kural" yazmak bakım borcudur. Gerçekçi hedef: **10–12 kural**, her biri gerçek bir olayla
gerekçeli. Katalog değil, **olay defteri**: "şu komut şu yüzünden tehlikeli" kaydı bir kez yazılır.

Maliyet tahminlerim de iyimserdi. Düzeltme:

| Madde | İlk yazdığım | Gerçekçi |
|---|---|---|
| `gizlilik --path` | ~40 satır | **~40 satır + 3 test** (doğru) |
| Dışarı gönderme sınıflandırıcısı (kabuk) | ~120–150 satır | **300–450 satır + 250 satır test** |
| Skill denetimi + baseline | ~200 satır | **250–300 satır**, ayrıca desen tablosu bakımı |
| Üç eksen | ~150 satır | **politika şeması değişikliği** + 150 satır + testler |

### 3.4 Kullanıcı — her ret bir tur

Kullanıcının kayıtlı tercihi: commit'ler onay sorulmadan atılır; akışın kesilmesi sevilmiyor. Kapı her rette
bir tur harcatıyor. Bu yüzden:

- Gölge kip **şart**, ama ölçümü doğru yapmak gerekli (N-3).
- Ret gerekçesi "bunun yerine şunu yap" demezse kullanıcı aynı denemeyi tekrarlar (P1-3 zaten bunu diyor).
- `human: true` istisnası (`gate.decide` destekliyor) kullanıcıya bırakılmalı; ajan bunu kendine veremez.

### 3.5 Lisans / hukuk

- `cc-safety-net` MIT, `SkillSpector` Apache-2.0, `trailofbits/skills` ve `ghostsecurity/skills` Apache/MIT.
  Fikir almak serbest; **kural metinlerini ve tablolarını kopyalamak** ayrı bir iş (telif + NOTICE).
  Karar: kendi adlarımız, kendi gerekçemiz; kopya varsa `THIRD_PARTY_NOTICES` şart.
- `tanviet12/vbsec` lisanssız görünüyor → **yalnız desen**, kod yok.
- `AxoraSecurity/agentguard` (2★) ve `AgriciDaniel/pya` (lisanssız) → örnek bile alınmaz, yalnız fikir.

### 3.6 Gizlilik ve yayın

- Proje deposu 2026-11-29'da **public**. Bu iki belge de public olacak.
- Kontrol ettim: yeni belgelerde ev dizini yolu yok; kullanıcı adı, e-posta, anahtar yolu yok. Sır yolu
  örnekleri (`~/.claude/.credentials.json`) kişisel veri değil, ürün bilgisi.
- **N-3 kritik:** gölge kipin günlüğü `log/` altına yazılırsa **git'e girer ve push edilir** (`log/` izleniyor).
  Komut metni oraya yazılamaz. Çözüm §4'te.
- Yeni iki belge README'de bağlantısız (orphan). Ya `docs/` listesine girer ya da `DECISIONS`'a özetlenip
  silinir. Belge sayısını büyütmek, açık çeviri borcunu (@unhs) da büyütüyor.

### 3.7 Ürün / öncelik — hangi iş gerçekten risk azaltıyor?

Tek kullanıcı, kendi makinesi, ajanla çalışıyor. Gerçek riskler sırasıyla:

1. **Sır public depoya kaçar** (en olası, geri alınamaz). → `gizlilik --path` + push öncesi kapı.
2. **Ajan veriyi dışarı gönderir** (enjeksiyon sonrası). → çıkış sınırı, MCP `send` boşluğu.
3. **Ajan çalışmayı siler** (`git reset --hard`, `rm -rf`). → yıkıcı sınıf.
4. Skill kurulumu. 5. Hint düzeyi hijyeni.

Önceki sıralamam 2'yi 4. sıraya koymuştu; yanlıştı. **2, 1'den sonra hemen gelir.**

---

## 4. Yeni bulgular

**N-1 — `Read` aracı bilerek açık.** `hook.py:66-67` yorumu aynen: "salt okunur araç … adında bu kökler
yoktur; yanlış pozitifin bedeli korumalı bir yolun o araçla OKUNAMAMASIDIR (Read aracı ve `bellek recall`
açık kalır)". Sonuç: okuma yasağı yalnız kabuğu kapatır, bir adımda atlatılır. **Korumayı okumaya değil
çıkışa koy.** *Bu, P0-2'yi iptal eder ve P0-1'in (b) maddesiyle birleştirir.*

**N-2 — MCP gönderim araçları kapıya hiç girmiyor.** `_MCP_WRITE_ROOTS` listesinde `send`, `post`,
`publish`, `share`, `comment` yok; ayrıca `is_write_tool` yol alanı istiyor, `gmail_send_message` gibi
araçlarda yol yok → hiç uğramaz. Bu, ortamda canlı bir kanal (gmail MCP). *Kapama: ad köklerine
`send/post/publish/share/mail` ekle ve bu araçlarda hedef yol yerine "çıkış" olarak sınıflandır.*

**N-3 — Gölge kip günlüğü git'e giremez.** `log/` izlenen ve push edilen bir dizin; komut metni oraya
yazılırsa sır sızdırma kanalı kendi günlüğümüz olur. Tasarım: `.bellek/golge.jsonl`, izinler `0600`,
`.gitignore`'a eklenir, ölçüm bitince silinir; satırda **komut yok**, yalnız `sınıf`, `karar`, `hedef türü`
(ör. `yol: ev/ssh`, `yol: proje`), `uzunluk`. İnceleme gerektiğinde kullanıcı o turu kendi gözünden hatırlar.

**N-4 — Günlükte komut metni yok, bu yüzden yanlış pozitif ölçülemiyor.** Bugünkü 75 retten hangisi gerçek
engel, hangisi sınama — kayıttan ayırt edilemiyor (`.git/(git remote)` 8 kez: `git remote -v` mi, `add` mi?).
N-3 bunu gölge kip için çözer; kalıcı günlük için **çözülmemeli** (gizlilik). Karar: kalıcı günlük sınıf
taşır, komut taşımaz.

**N-5 — Davranış eşiği, desen listesinden ucuz.** Tek komutu kusursuz ayrıştırmak yerine tur düzeyinde
say: "bir turda 3+ farklı hassas yol okundu/3+ dışarı gönderim denemesi" → dur. Ucuz, desen bakımı yok,
enjeksiyonun *ritmini* yakalar. `ThreatDefence/agentic-attack-detections`'ın tek taşınabilir fikri bu.

**N-6 — P0-1 ile P0-2 tek birim.** İkisi de aynı komut ayrıştırmasını ister; iki kez yazmak iki kez
bakım demek. Tek modül: `shellgate.effects(cmd) -> [Sınıf]` (yıkıcı, çıkış, ödeme). Sır okuma **sınıf
değil, çıkış sınıfının gerekçesi** olur ("bu komut hassas bir dosyayı dışarı taşıyor").

**N-7 — Eksen açmak politika şeması değişikliği.** Ölçtüm: `gate.decide(root, "destructive", …)` bugün
`permit=False, reason="axis_denied"` döndürüyor — yani "canlandırmak" `deny` kuralını olduğu gibi
bırakıp çağıran eklemek **bütün kabuğu reddeder**. Gereken: kural türü `classified` (allow < protected_paths
< classified < deny), `_STRICTNESS` güncellemesi, bilinmeyen kural → yine `deny` (fail-closed), ve
`policy_sha256` değişimi. Eski günlük satırları eski hash'i taşımaya devam eder; `doctor`'ın "politika
farkı" uyarısı bir kez görünür. *Bu, 150 satırlık bir iş değil, sözleşme değişikliğidir; DECISIONS'a
S-xx olarak yazılmalı ve S-20'yi açıkça süpersede etmeli.*

**N-8 — `policy` ekseni vault dışını serbest bırakıyor.** Ölçtüm: `decide(vault,"policy",{target:"/etc/passwd"})`
→ `permit=True, outside_vault`. Yani `~/.gemini/config/hooks.json` gibi **vault dışı** bir kanca dosyası bu
eksenle korunamaz. Açık görev `@4zkp`'nin (agy kancası kendini kaldırmasın) kök nedeni bu: koruma vault
göreli glob. Çözüm ayrı bir "ev yolları" listesi ya da çıkış/yıkıcı sınıflandırıcısında "ev yapılandırması"
hedef türü.

**N-9 — Proje tarafında push kapısı yok.** Vault'ta `senkron` her push'ta `gizlilik` çağırıyor; projede
kimse çağırmıyor. `git push` bir çıkış kanalıdır ve en olası sızma yolu. *Kapama: `git push` sınıflandırıldığında
hedef dal/uzak public ise gönderilecek aralığa `gizlilik --path` uygula; sır varsa `human` iste.*

**N-10 — Yeni belgeler bağlantısız.** README'nin `docs/` bağlantı listesinde yok. Karar: bu denetim belgesi
kalıcı, ilk iki belge **tek bir belgeye indirilir** (çeviri borcunu büyütmemek için). Birleştirme
yapılmazsa üç belge üç yerde bayatlar.

---

## 5. Revize plan

| Sıra | İş | Neden bu sırada | Kapanış kanıtı |
|---|---|---|---|
| 1 | `bellek gizlilik --path <dizin>` | En ucuz, en olası riski (public depoya sır) doğrudan keser | Sırlı sahte depo → çıkış 1; temiz → 0; KISMİ → 2 |
| 2 | **Çıkış sınırı** (`shellgate.effects`) + MCP `send` kökleri | N-1/N-2/N-6: gerçek sınır burada; okuma yasağı tiyatro | `curl -d @f` ret; `gmail_send` ret; `ls` geçer; gölge kipte hiçbiri reddedilmez |
| 3 | `git push` öncesi proje taraması (N-9) | Public depoya sır = geri alınamaz | Sırlı commit'i olan depo → push ret |
| 4 | `skill denetle` + baseline | Yeni yetenek, ama bakım ister | Görünmez talimatlı skill → yüksek; baseline ikinci koşuda sessiz |
| 5 | `classified` kural türü + eksenler | Sözleşme değişikliği; önce 2'nin verisi gerekli | Karar tablosu testleri; bilinmeyen kural → deny |
| 6 | `ders denetle`, tortu risk kaydı, `devret --review` | Kalite ve bakım borcu | Ders ↔ kanıt tablosu; RR-1..RR-n fixture'ları |

**Çıkarılanlar:** "hassas okuma sınıfı" (N-1), "üç ekseni 150 satırla canlandır" (N-7), "gölge günlüğü `log/`a"
(N-3), "ikinci entropi dedektörü" — bu son madde hâlâ mantıklı ama öncelik değil: çıkış sınırı, sırrın
*nereden* okunduğundan bağımsız çalışır.

---

## 6. Kendime çıkardığım dersler

1. **Sayıyı grep'le değil ayrıştırıcıyla al.** Biçim değişince `grep -c` sessizce yanlış cevap verir; JSON'da
   tek bir boşluk 3971 olayı 0 gösterdi.
2. **Bir koruma önerisinden önce "hangi araçtan geçer" sorusunu sor.** Araç kapsamını yazmadan öneri yazmak,
   kapının kendi belgesinde yasakladığı şeyi (kanıtsız "çalışıyor") yapmak.
3. **Maliyeti satırla değil sözleşmeyle ölç.** `classified` kural türü 20 satır kod ama bir sözleşme
   değişikliği; şemayı değiştiren iş "küçük" sayılmaz.
4. **Ölçüm verisinin kendisi bir gizlilik kararıdır.** Gölge kip, "daha çok kayıt" demek; kayıt yeri
   seçilmeden ölçüm planı tamam sayılmaz.
5. **Videoyu değil boşluğu ölç.** Videonun 12 deposu ilginç; ama bellek için karar veren şey kendi
   günlüğümüzdeki 3971 olay ve 75 ret oldu.

---

## 7. Kullanıcının kararına kalanlar

1. **Okuma mı, çıkış mı?** Ben çıkış diyorum (N-1). Okumayı da kapatmak isterse `Read` aracı için ayrı bir
   kural gerekir ve `bellek recall`/`show` bundan etkilenmemeli.
2. **Proje push kapısı ne kadar sert?** Sır varsa tamamen durdurmak mı, `human` onayıyla geçirmek mi?
3. **Gölge kip süresi/ölçütü.** Öneri: 200 kabuk komutu ya da iki hafta; yanlış pozitif %5 altı.
4. **Üç belge mi, bir belge mi?** Ben birleştirme öneriyorum (N-10).
5. **`classified` kural türü kabul mü?** Bu, `policy.json` sözleşmesini ve S-20'yi değiştirir; kullanıcı
   onayı olmadan yapılmamalı.

## Kanıt dizini

- `hook.py:42, 55-90` — yazma araçları, `_MCP_WRITE_ROOTS`, "Read aracı açık kalır" yorumu
- `gate.py:25, 60-67, 184-230` — `AXES`, `_STRICTNESS`, `decide_with`, `outside_vault`
- `cli.py:1964-1997` — `cmd_gizlilik` (KISMİ + çıkış 2)
- Vault günlüğü: `log/2026-11-12.jsonl` … `log/2026-12-01.jsonl` (3971 kapı olayı, 56 kabuk, 75 ret)
- `kenryu42/cc-safety-net` (MIT) — `src/core/rules/{secret,destructive}.ts`, `docs/residual-risk.md`;
  kopya incelemeden sonra silindi: `git clone --depth 1 https://github.com/kenryu42/cc-safety-net`
- `obra/superpowers` — `README.md` (16 kurulum başlığı), `skills/`, `hooks/hooks.json`;
  aynı şekilde: `git clone --depth 1 https://github.com/obra/superpowers`
