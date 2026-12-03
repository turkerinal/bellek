# Yerel inceleme — 13 depo, iki soru

> **English note:** local inspection notes (2026-12-01): the 13 repositories from the security round-up and
> `obra/superpowers` were cloned and read at source level. Part 1 lists what `bellek` should take from them,
> part 2 how `bellek` and Superpowers fit together when building an outside application. Kept in Turkish as a
> historical record. Current documentation: [README.md](../README.md).

> **Denetim notu:** bu belge birinci geçiştir; ardından yedi ayrı bakış açısıyla denetlendi
> (`docs/DENETIM-2026-12-01-notlarin-denetimi.md`). Altı sayı yanlıştı; **P0-2 iptal edildi** (okuma aracı
> bilerek açık, sınır okuma değil çıkış), **P0-1 şema değişikliği çıktı** (`deny` ekseni bütün kabuğu reddeder),
> `policy` ekseninin vault dışını serbest bıraktığı ölçüldü, maliyetler iyimserdi. Düzeltmeler aşağıya işlendi;
> çelişki varsa **denetim belgesi üstündür**.

Kaynaklar `git clone --depth 1` ile `/tmp/opencode/repos/` altına indirildi ve **kaynak düzeyinde** okundu;
inceleme bitince kopyalar silindi (RAM'de çalışma dizini bırakılmaz) — aynı komutla yeniden alınır.
önceki belge (`GUVENLIK-ARASTIRMASI-2026-12-01.md`) yalnız README ve doğrulanmış meta veriye dayanıyordu.
Bu belge okunan satırların sayısını ve yerini verir; her iddia dosya:satır ile geri izlenebilir.

| Depo | Boyut | Okunan yer |
|---|---:|---|
| `kenryu42/cc-safety-net` | 14 MB | `src/gate/secret/secret-protection.ts` (3522), `src/core/rules/secret.ts` (543), `destructive.ts` (660), `interpreters.ts` (682), `src/core/policy/store.ts`, `docs/residual-risk.md`, `docs/config-recovery.md` |
| `NVIDIA/SkillSpector` | 18 MB | `nodes/analyzers/static_patterns_prompt_injection.py`, `whitespace_padding.py`, `yara_rules/`, README (tarama/baseline/coverage) |
| `anthropics/defending-code-reference-harness` | 3,0 MB | `docs/best-practices.md`, `docs/triage.md`, `harness/dedup.py`, `harness/judge.py` |
| `cloudflare/security-audit-skill` | 588 KB | `validate-coverage-ledger.cjs`, `validate-findings.cjs`, `report-schema.json`, `VALIDATION-AND-REPORTING.md` |
| `tanviet12/vbsec` | 5,6 MB | `scripts/check-lessons.py`, `tests/lessons-map.json`, `skills/vbs-scan-security/rules/` |
| `obra/superpowers` | 2,9 MB | 15 `skills/*/SKILL.md`, `hooks/hooks.json`, `docs/README.opencode.md`, `docs/plans/` |
| `trailofbits/skills`, `ghostsecurity/skills`, `agamm/claude-code-owasp`, `AgriciDaniel/pya`, `codexstar69/bug-hunter`, `AxoraSecurity/agentguard`, `ThreatDefence/agentic-attack-detections` | — | dizin yapısı, birer temsilî dosya |

---

# Bölüm 1 — `bellek` için ne çıkıyor

## 1.1 Ölçülen gerçekler (önceki belgedeki tahminlerin yerine)

| Bulgu | Kanıt |
|---|---|
| `cc-safety-net` sır koruması 3522 satır; 46 kural kimliği, 53 etiket, 21 dosya uzantısı (denetimde düzeltildi) | `secret-protection.ts`, `secret.ts` |
| Sır kural kataloğu ~15 kodlama-CLI kimlik dosyasını kapsıyor: `~/.claude/.credentials.json`, `~/.codex/auth.json`, `~/.gemini/config/hooks.json`, `~/.config/opencode/...` | `secret.ts:185-410` |
| Yıkıcı komut kuralları 74 kimlik: `git.reset-hard`, `git.clean-force`, `git.push-force`, `rm.recursive-force-root-or-home`, `find.delete`, `dd.device-write`, `mkfs.device`, `disk.erase`, `shred.target` | `destructive.ts` |
| Aynı proje üç güvenlik düzeyi tanımlıyor: `standard` (kara liste), `strict`, `paranoid` (fail-closed) | `src/core/policy/store.ts`, README |
| Kendi sınırlarını yazıyor: "static pre-execution layer, sandbox değil"; çalışma anında kurulan yollar (ör. `chr(46)+chr(101)+…`) **kapsam dışı** | `docs/secret-protection-known-limitations.md` |
| Atlatma aileleri tek tek hükme bağlanmış: RR-1…RR-n kaydı, her biri bir strict/paranoid fixture'a bağlı | `docs/residual-risk.md`, `docs/residual-risk-registry.json` |
| SkillSpector deseni: P1 talimat ezme, P2 gizli talimat (sıfır genişlikli), P3 dışarı sızdırma, P4 davranış manipülasyonu, P9 boşluk dolgusu, SC8 `.pyc` taşıma | `static_patterns_prompt_injection.py:1016-1182`, `whitespace_padding.py` |
| SkillSpector "kapsam" dürüstlüğü: `--exclude` bile kapsamı **kısmi** yapar ve `SAFE` önerisini engeller; `--fail-on-incomplete` | README, "Explicit scan scope" |
| Anthropic harness: keşif ile doğrulama **ayrı**; doğrulayıcı temiz sandbox'ta, yazarla aynı geçmişi paylaşmaz; "model doğrulayıcıyı tatmin etmeye çalışır, buna karşı sertleş" | `docs/best-practices.md`, "Verification" |
| Aynı yerde üçlü yargıç deseni: bulan → eleştirmen → hakem; hakem yalnız iki raporu okur | `docs/best-practices.md`, "judge" |
| Yineleme tespiti iki aşamalı: aynı dosya + aynı kategori + 10 satır yakınlık (deterministik), sonra anlamsal | `docs/triage.md` |
| Cloudflare skill'i modelin çıktısını **şemayla** doğruluyor: `report-schema.json` + `validate-findings.cjs`, validator'ın kendi testleri var | aynı dizin |
| `vbsec`: her ders bir test vakasına bağlı olmalı; bağlanmayan ders `todo` sayılır ve **kırmızı** verir; kapsam dışı olan `reason` yazmak zorunda | `scripts/check-lessons.py` |

## 1.2 Asıl düzeltme: kod ile doküman çelişiyor

`gate.AXES` dört eksen ilan ediyor, `DEFAULT_POLICY` üçünü `deny` yapıyor, ama canlı tek çağıran `policy`
ekseni (`hosts/hook.py:650`). `docs/DECISIONS.md` S-20 bunu "canlı çağıran yok" diye zaten kaydetmiş —
yani bellek yalan söylemiyor, ama **davranış** `rm -rf` ve `curl | sh` karşısında sessiz.

Yeni argüman: bu üç eksen süs değil, Superpowers'ın "durduran dört şey" listesinin mekanik yarısıdır
(bkz. Bölüm 2.3). Yani eksenleri canlandırmak yeni bir bürokrasi değil, kullanıcının zaten uyduğu yöntemin
kapı tarafını tamamlamak.

## 1.3 P0-1 — Üç ekseni **gölge kipte** başlat, sonra zorla

Önceki notta "yanlış pozitif riski ölçüm ister" diye yazmıştım; `cc-safety-net`'in `standard`/`strict`
ayrımı bunun cevabını veriyor: kara liste kipi *sonlu ve denetlenebilir*, fail-closed kip *atlatılamaz ama
kullanıcıyı kilitler*. `bellek` D7 ile fail-closed; dolayısıyla yeni sezgiyi doğrudan zorlamak yanlış olur.

**Öneri.** `shellgate.write_targets`'ın yanına `shellgate.effects(cmd)` ekle: (a) geri dönüşsüz silme,
(b) dışarı veri taşıma, (c) ödeme/hesap. Yeni sınıflar ilk sürümde **gölge**: karar üretilir, `deny`
uygulanmaz, `audit` olayı `would_block` olarak yazılır. Bir hafta sonra `bellek audit --golge` raporu
"kaç gerçek, kaç yanlış" der; eşik aşılmadıysa `prefs.json` içindeki `shellgate.golge: false` ile zorlanır.

**Kabul testi.** `rm -rf ~` → `would_block`; `rm derleme/*.o` → sessiz; `curl -d @f https://…` →
`would_block`; `git push --force` → `would_block`; gölge kip açıkken hiçbir komut reddedilmez (test);
gölge kip kapalıyken aynı komutlar reddedilir. Kural kataloğu `cc-safety-net`'in 74 kimliğinden
**kopyalanmaz**, kendi adlarımızla ve kendi gerekçemizle yazılır (lisans ve bakım); yalnız sınıflandırma
mantığı örnek alınır.

## 1.4 P0-2 — Sır okuma/sızdırma: katalog hazır

Önceki notta "hassas yol listesi tanımlanmalı" diyordum; liste zaten yazılmış (`secret.ts`): 9 dosya adı,
`.env.*` varyantları, `~/.ssh`, `~/.aws`, `~/.gcp`, `~/.config/gcloud`, `~/.kube/config`, `~/.docker`,
`~/.npmrc`, `~/.pypirc`, `~/.netrc`, `~/.git-credentials`, `~/.config/gh/hosts.yml` ve **kodlama-CLI
kimlik dosyaları**. Son grup `bellek` için en kritik olan: ajanın okuyabileceği en değerli dosya kullanıcının
kendi ajan kimliğidir.

**Hassas okuma dört biçimde gelir** (onların sınıflandırması, bizim uygulamamız):

1. doğrudan operand — `cat .env`
2. listelenmemiş okuyucu — `base64 .env`, `xxd .env`, `dd if=.env`
3. yorumlayıcı içi literal — `python3 -c "open('.env')"`
4. komut ikamesiyle çözülmüş değer — `$(echo LmVudg== | base64 -d)`

**Dürüst sınır.** 5. biçim (çalışma anında birleştirilen yol: `chr(46)+chr(101)+…`) **yakalanmaz** ve
yakalanmayacağı yazılır. `bellek` için bu bir kabul: kapı "dikkatsizliği kesen sezgi"dir, sandbox değil
(S-46'nın aynı cümlesi).

**Kabul testi.** Dört biçimin her biri için bir ret; `cat docs/.env.example` ve `ls ~/.ssh` geçer;
ret gerekçesinde **sır değeri yok** (yalnız yol adı); `~/.gemini/config/hooks.json` yazma girişimi de
reddedilir — bu, açık görev `@4zkp`'nin (agy kancası kendini kaldırmasın) doğal çözümü.

## 1.5 P0-3 — `bellek gizlilik --path <dizin>` (değişmedi, en ucuz iş)

`gizlilik.push_check(root)` herhangi bir git kökünü kabul ediyor; CLI yalnız `find_vault` ile çağırıyor
(`cli.py:1964`). `--path` eklemek ~40 satır. **Bir düzeltme (denetimde):** kapsam dürüstlüğü zaten var —
`cmd_gizlilik` tavanda "KISMİ: tarama tavanı aşıldı" yazıyor ve çıkış 2 veriyor; eksik olan yalnız `--path`.
Bu satırın ilk hâli "CLI göstermiyor" diyordu, **yanlıştı**.

## 1.6 P1-4 — `bellek skill denetle`: desen tablosu + **baseline**

SkillSpector'ın 71 desenini almak bakım borcu; ama dört tanesi ucuz ve yüksek getirili:

| Desen | Neden | Uygulama |
|---|---|---|
| sıfır genişlikli / görünmez talimat | SKILL.md gövdesinde gizli emir | karakter kümesi + "insan gözüyle görünmez" raporu |
| talimat ezme cümleleri ("önceki talimatları yok say") | dolaylı enjeksiyon | kısa cümle listesi, çok dilli |
| `curl\|wget\|nc` + POST/anahtar sözcüğü | dışarı sızdırma | komut deseni |
| `__pycache__` / `.pyc` taşıma | kaynağı görünmeyen kod | dosya adı |

**Baseline şart.** SkillSpector'ın `baseline` yaklaşımı olmadan tarama ikinci koşuda gürültüye dönüşür ve
yok sayılır. `bellek skill denetle --baseline` kabul edilen bulguları `.bellek/skill-baseline.json`'a yazar;
sonraki tarama yalnız **yeni** bulguyu gösterir. Baseline dosyası `protected` listesine girer (ajan kendi
bulgusunu silemesin) — bu, mevcut `policy.json` deseniyle aynı.

## 1.7 P1-5 — Tortu risk kaydı (yeni, `cc-safety-net`'ten alınacak en iyi fikir)

Bugün "kabuk kapısı atlatılabilir" cümlesi `docs/DECISIONS.md` S-46'da tek paragraf. Onların yaptığı:
her atlatma **ailesi** tek tek hükme bağlanmış, her birine bir fixture bağlanmış, böylece tartışma her
turda yeniden açılmıyor.

**Öneri.** `docs/RESIDUAL-RISK.md` + `tests/test_shellgate_rr.py` içinde aile başına bir vaka:
`RR-1 değişken birleştirme`, `RR-2 base64 ile çözülen hedef`, `RR-3 yorumlayıcı içi kod`,
`RR-4` `eval`/`source` ile dolaylı yürütme… Her aile için "hangi kipte durur, hangi kipte durmaz" yazılır.
Yeni bir atlatma bulunduğunda kural: **önce fixture, sonra düzeltme**. Bu, `bellek`'in "kanıt çürür, kayıt
silinmez" (D4) tavrının güvenlik tarafındaki karşılığıdır.

## 1.8 P1-6 — `bellek ders denetle`: ders ↔ kanıt bağı (vbsec'ten)

`vbsec`'in `check-lessons.py`'si şunu zorluyor: her ders ya bir test vakasına bağlı (`covered`) ya kapsam
dışı gerekçeli (`out_of_scope`) ya da **kırmızı** (`todo`). `bellek`'te ders kayıtları var ama "bu ders
gerçekten uygulanıyor mu" sorusunun makinece cevabı yok — açık görev `@bjbl` tam bu.

**Öneri.** `bellek ders denetle`: her `lesson` kaydı için (a) `--ref` ile bağlandığı dosya hâlâ var mı,
(b) kayıt bir test/kural dosyasına işaret ediyor mu, (c) hiçbiri yoksa `kanıtsız` olarak listele. Çıkış
kodu 1 yalnız `kanıtsız` sayısı arttığında. Bu, `@qyfu`'nun (bayat karar kayıtları) yarısını da kapatır.

## 1.9 P2-7 — `bellek devret --review`: temiz bağlamlı inceleme

Anthropic harness'ın en güçlü cümlesi: *"doğrulayıcı, yazarın dokunmadığı temiz bir sandbox'ta çalışır;
test edilen şeyden başka hiçbir şey geçmez."* `bellek`'te `devir.py` zaten başka CLI'ya salt-okunur iş
devrediyor. Eksik olan, **inceleme için** asgari istem: spec + `git diff` + test çıktısı; oturum geçmişi,
yazarın gerekçeleri ve kart **yok**.

**Neden önemli.** Aynı oturumda inceleyen ajan, yazarın rasyonalizasyonunu miras alır ve onaylar. Bu bir
güvenlik özelliği kadar bir kalite özelliği. Superpowers da aynı şeyi istiyor (taze alt ajan); `bellek`
bunu kendi `devir` mekanizmasıyla host'tan bağımsız yapabilir.

## 1.10 Sıra

> **Denetimden sonra değişti.** Bu listenin ilk hâli P0-2'yi (sırrı okumayı engelle) ikinci sıraya koyuyordu;
> o madde iptal edildi (depo salt-okunur `Read` aracı açık — `hook.py:66`) ve yerine **çıkış sınırı** geldi.
> Gerekçe: `docs/DENETIM-2026-12-01-notlarin-denetimi.md` N-1, N-2, N-6, N-9, N-7.

1. **P0-3** `gizlilik --path` — bir akşam.
2. **Çıkış sınırı** (`shellgate.effects` + MCP `send` kökleri) — N-1/N-2/N-6.
3. **Proje push kapısı** — N-9.
4. **P1-4** `skill denetle` + baseline.
5. **P0-1** üç eksen, `classified` kural türüyle ve **gölge kipte**; ölçüm sonrası zorla — N-7.
6. **P1-5** tortu risk kaydı, **P1-6** ders denetimi, **P2-7** temiz inceleme.

---

# Bölüm 2 — Harici uygulama geliştirirken: `bellek` + Superpowers

## 2.1 Bugünkü durum

`bellek/gelistirme.py` (S-96) Superpowers'tan **iki** parçayı almış: TDD ve "kanıt olmadan bitiriyorum
deme" (verification-before-completion). Modülün başlığında bilinçli olarak alınmayanlar da yazılı: beceri
yükleme zorunluluğu ve her oturuma giriş metni (token maliyeti, kullanıcının kurallarıyla çakışma).

Yani soru "Superpowers'ı alalım mı" değil; **kalan 13 beceriden hangisi `bellek`'in taşıyabileceği
kadar deterministik**. Superpowers 15 beceriden oluşuyor:

| Beceri | Ne yapar | `bellek`'e taşınabilir mi |
|---|---|---|
| `brainstorming` | fikir → spec, seçenekleri ayrı mesajda sun | **Hayır** (insan diyaloğu; taklit edilirse sahte onay üretir) |
| `writing-plans` | dosya/signature/test düzeyinde plan | **Kısmen**: planın *saklanması* alınır, *yazılması* modelde kalır |
| `subagent-driven-development` | taze ajan/görev, ledger, "ruling" | **Kısmen**: ledger ve ruling → `audit` + `decision` kaydı |
| `test-driven-development` | kırmızı→yeşil | **Alındı** (S-96) |
| `verification-before-completion` | taze kanıt zorunluluğu | **Alındı** (S-96) |
| `requesting-code-review` / `receiving-code-review` | taze bağlamlı inceleme, performatif onay yasağı | **Evet**: `devret --review` (1.9) |
| `dispatching-parallel-agents` | bağımsız işler için ayrık bağlam | **Hayır** (host'un işi; `bellek` ajan açmaz) |
| `systematic-debugging` | kök nedene inme disiplini | **Kısmen**: hata kaydı + tekrar deneme sayacı |
| `using-git-worktrees` | iş izolasyonu | **Evet**: dal/worktree uyarısı (2.4) |
| `finishing-a-development-branch` | test → seçenek menüsü → temizlik | **Kısmen**: "yeşil değilse menü yok" kapısı |
| `writing-skills` | beceriyi baskı senaryosuyla sınama | **Evet**: `@bjbl` zaten açık |
| `using-superpowers`, `diagnosing-superpowers` | beceri yükleme zorunluluğu | **Hayır** (bilinçli reddedildi) |

## 2.2 İş bölümü

| Katman | Superpowers | `bellek` |
|---|---|---|
| **Süreç** (ne zaman spec, ne zaman plan, hangi sırayla) | ✅ | ❌ — metodoloji ikinci kez yazılmaz |
| **Süreklilik** (bir sonraki oturumda "nerede kalmıştık") | ❌ (plan dosyası session'a bağlı) | ✅ kayıt + kart + `recall` |
| **Kurallar** (kullanıcı tercihleri, proje dersleri) | ❌ | ✅ scope'lu kayıtlar |
| **Kapı** (yıkıcı/sır/dış iletişim) | sözel "dört dur" | ✅ mekanik kapı (eksenler canlanınca) |
| **Kanıt** (test çalıştı mı) | sözel zorunluluk | ✅ tetikleyici + sayaç |
| **Taşıma** (hangi host: Claude, Codex, OpenCode, agy) | 16 host kurulum bölümü | 8 host, aynı motor |

Cümle: **Superpowers ne yapılacağını, `bellek` ne olduğunu ve neye izin verilmediğini bilir.** İkisi
çakışmıyor, çünkü biri turun içinde, öteki turlar arasında yaşıyor.

## 2.3 En güçlü bağ: "durduran dört şey" = kapının dört ekseni

Superpowers plan yürütürken yalnız dört durumda durur: (1) geri dönüşsüz/yıkıcı işlem, (2) güvenlik
açısından hassas eylem, (3) bu worktree dışında yan etki (merge, paylaşılan dala push, yayın), (4) plan
her yönde tahminden ibaret. Geri kalan her şeyde **hüküm verir** (`Ruling: … — neden — yanlışsa maliyeti`).

Bu dördün ikisi `bellek`'in ölü eksenleridir: (1) → `destructive`, (3) → `external_comm`. Yani eksenleri
canlandırmak, Superpowers'ın sözel listesini mekanik hâle getirmek demek. Bu, 1.3'teki gölge kip
önerisinin gerekçesini de veriyor: süreç zaten "dur" diyor, kapı yalnız **sürecin unutulduğu yerde**
devreye girer.

**Ruling'ler nereye yazılır.** `bellek`'te `kind=decision` var. Geliştirme modu (S-96) bugün yalnız TDD ve
kanıt hatırlatıyor; bir cümle eklemek yeter: *"Hüküm verdiysen (`Ruling:`) tur sonunda `bellek write --kind
decision` ile yaz."* Böylece plan sapması sonraki oturumda `recall` ile bulunur — Superpowers'ın ledger'ı
worktree silinince kaybolur, `bellek`'inki kalır.

## 2.4 Worktree ve dal uyarısı (deterministik, ucuz)

Kural zaten var (`@uy3p`: worktree'ye bağlantı eklendiyse `git add -A` kullanılmaz). Makinece denetimi yok.
Geliştirme modu, kod yazımı başladığında **bir kez**: depo kökünde mi, dal `main`/`master` mı, çalışma
ağacı temiz mi — üçünü söyler. Superpowers'ın `using-git-worktrees` becerisinin metni taşınmaz; yalnız
tetikleyicisi taşınır. Yanlış pozitif riski yok: bilgi, ret değil.

## 2.5 Planın kalıcılığı — en büyük pratik boşluk

Superpowers planı `docs/superpowers/plans/YYYY-MM-DD-*.md` dosyasına yazıyor ve işi taze ajanlara
bölüyor. Oturum sıkıştığında ya da host değiştiğinde plan **o depoda** kalır; `bellek`'in kartı ise
"nerede kalmıştık"ı bilmez.

`bellek`'te `procedure` kaydı zaten `skills/<ad>/SKILL.md` üretiyor (`skill.py`). Plan da bir prosedürdür:
adımlar, dosya hedefleri, kabul testleri. **Öneri:** `bellek plan` (ya da `write --kind procedure
--skill <ad>`), planı kayıt olarak saklar; kart satırı "açık plan: X, 3/8 adım" der; sıkıştırmadan sonra
`recall "plan X"` adımları getirir. Depo dosyası yine yazılır (ajan oradan çalışır), ama **tek doğru
kaynak vault** olur — `notes/**` değişmez, plan `procedure` olarak `authored` kalır.

Bu, `bellek`'in var olan üç parçasını birleştirir (procedure → skill, task, kart) ve yeni kavram
getirmez. Yapılmazsa Superpowers kullanan her oturum, sıkıştırma sonrası planı yeniden keşfetmek zorunda.

## 2.6 İki kanca, iki enjeksiyon: token maliyeti

`bellek` SessionStart'ta kart enjekte ediyor; Superpowers da `hooks/hooks.json` ile `SessionStart`
(match: `startup|clear|compact`) enjekte ediyor ve `using-superpowers` **her yanıttan önce** beceri
yüklemesini zorunlu kılıyor. İkisi bir arada:

- Bağlam iki kez açılış metni öder; Superpowers metni "1% ihtimal varsa bile yükle" diyerek tur başına
  ek araç çağrısı üretir.
- `bellek`'in `prefs.json` `mode=ekonomik` seçimi bunu dengelemez, çünkü karar `bellek`'te değil.

**Öneri.** Belgelenmiş bir ayrım: Superpowers **etkileşimli geliştirme oturumlarında** açık, toplu alt ajan
koşularında kapalı. `skillscan.py` zaten toplam tanım maliyetini ölçüyor (`ESIK_TOPLAM_KARAKTER = 5000`);
rapor Superpowers'ın payını ayrı satırda göstermeli — kullanıcı "bu 15 beceri bana 4K karaktere mal
oluyor" bilgisini görsün.

## 2.7 Kurulum sırası ve sahiplik

Superpowers OpenCode'a `plugins` dizisiyle kuruluyor; `bellek` `opencode.json`'ı **korunan yol** sayıyor
(`DEFAULT_POLICY`). Sonuç: ajan kendi kendine Superpowers kuramaz, kullanıcı kurar; ajan kuramadığı gibi
kaldıramaz da. Bu bir tesadüf değil, `@4zkp`'nin (ajan kendi kancasını kaldıramasın) doğal uzantısı ve
doğru yön: **güvenlik araçlarının kurulumu insanın elinde kalır.**

## 2.8 Harici uygulamada pratik akış (öneri)

```text
1. brainstorming        → insan + ajan, spec (Superpowers)
2. write --kind decision → spec kabulü ve gerekçesi (bellek, kalıcı)
3. writing-plans        → plan dosyası (Superpowers)
4. write --kind procedure --skill → plan vault'ta (bellek; sıkıştırmaya dayanır)
5. uygulama             → TDD + kanıt kapısı (bellek geliştirme modu, S-96)
   her sapmada           → Ruling → write --kind decision
6. devret --review      → taze bağlamlı inceleme (bellek)
7. gizlilik --path .    → yayın öncesi sır/kişisel veri taraması (bellek)
8. finishing-a-development-branch → menü yalnız testler yeşilse (Superpowers)
```

7. adım bugün yok; bu yüzden harici uygulamada `bellek`'in sağladığı koruma **vault'ta bitiyor**. En
somut kazanç sırası: 7 → 4 → 6.

---

# Bölüm 3 — Alınmayacaklar (kanıtla)

| Öneri | Kaynak | Neden alınmıyor |
|---|---|---|
| Üç güvenlik düzeyi (`standard`/`strict`/`paranoid`) | cc-safety-net | `bellek` D7 ile tek kipte fail-closed; iki kip iki farklı güvence iddiası demek, kullanıcı hangisinde olduğunu unutur. Katalog alınır, kip alınmaz |
| Bozuk yapılandırmada "düşür, kilitleme" | cc-safety-net `docs/config-recovery.md` | Onların gerekçesi (kullanıcıyı kilitlememe) `bellek`'in D7'siyle çelişiyor; `bellek`'in politikası kullanıcıya ait ve `protected`, bozulma hâli ayrı bir tartışma. **Not:** bu çelişki DECISIONS'a bir kayıt olarak yazılmalı, sessizce bir taraf seçilmemeli |
| 71 desenli tam tarayıcı + LLM yargıcı | SkillSpector | Çekirdekte model/ağ yok (D2); desen bakımı tek geliştirici için sürdürülemez. Dört desen + baseline alınır |
| OSV.dev canlı CVE sorgusu | SkillSpector | Ağ bağımlılığı; çevrimdışı kurulum ilkesi |
| 16 host desteği | cc-safety-net, Superpowers | `bellek` 8 hostta canlı doğrulanmış; doğrulanmamış yüzey "çalışıyor" sayılmaz (S-19) |
| `using-superpowers` zorunlu yükleme | Superpowers | S-96'da bilinçli reddedildi; "1% ihtimal" kuralı tur başına araç çağrısı üretir ve kullanıcının kendi kurallarıyla çakışır |
| Ajanın kendi kendine güvenlik aracı kurması | hepsi | `@4zkp` ve korunan `opencode.json`: kurulum insanın elinde |
| YouTube/red-team içeriğini ürüne çevirmek | ThreatDefence | SOC ölçeğinde Sigma/KQL; tek kullanıcılı yerel vault'ta karşılığı yok |

---

# Bölüm 4 — Açık sorular (karar bekleyen)

1. **Gölge kip ne kadar sürer?** Bir hafta mı, 200 komut mu? Ölçüt: yanlış pozitif oranı %5'in altı.
2. **Sır korumasında "kullanıcı isterse" istisnası olacak mı?** `cc-safety-net` `allow-paths` ile izin
   veriyor ve bunu `protected` sayıyor. `bellek`'te karşılığı `policy.json` + `human` bayrağı; ajan
   yazamaz, kullanıcı yazar. Aynı desen yeterli mi?
3. **Plan kaydı `procedure` mı, ayrı bir `plan` türü mü?** `procedure` yeniden kullanılabilir bilgi;
   plan tek seferlik. Aynı türe koymak skill listesini kirletir. Ayrı tür şema değişikliği demek —
   `decision` + `task` birleşimi yeterli olabilir.
4. **Superpowers kurulu mu kalacak?** Karar kullanıcıda; belge iki kipin nasıl birlikte yaşadığını
   yazıyor, hangisinin açık olacağını değil.

## Kaynaklar

- Yerel kopyalar: 2026-12-01'de `git clone --depth 1 https://github.com/<sahip>/<ad>` ile alındı, incelemeden sonra silindi
- `kenryu42/cc-safety-net` — `docs/residual-risk.md`, `docs/secret-protection-known-limitations.md`, `src/core/rules/{secret,destructive}.ts`
- `NVIDIA/SkillSpector` — `nodes/analyzers/`, README (baseline, kapsam)
- `anthropics/defending-code-reference-harness` — `docs/best-practices.md`, `docs/triage.md`
- `cloudflare/security-audit-skill` — `validate-coverage-ledger.cjs`, `report-schema.json`
- `tanviet12/vbsec` — `scripts/check-lessons.py`, `tests/lessons-map.json`
- `obra/superpowers` — `skills/*/SKILL.md`, `hooks/hooks.json`, `docs/plans/`
- Proje içi: `bellek/gelistirme.py` (S-96), `docs/DECISIONS.md` S-19, S-20, S-46, S-60, S-91,
  `docs/GUVENLIK-ARASTIRMASI-2026-12-01.md`
