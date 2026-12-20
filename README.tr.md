# bellek

**Markdown-kanonik, deterministik, yerel ajan hafızası.** Claude Code, OpenCode, Codex,
Antigravity CLI (`agy`) ve Hermes oturumlarına kullanıcıyı, kararları, açık işleri ve dersleri kaynaklı olarak hatırlatır.
Yazma yolu ağ ve model çağırmaz; doğruluk kaynağı insan-okur Markdown dosyalarıdır, SQLite
indeksi silinip yeniden kurulabilen bir türevdir. Sıfır bağımlılık: Python ≥ 3.10.12 stdlib.

> English: [README.md](README.md)

## Kurulum

### Kolay kurulum (ajanla, önerilen)

Herhangi bir klasörde bir ajan CLI'si (Claude Code, OpenCode, Codex, agy…) aç ve şu mesajı gönder:

```text
https://raw.githubusercontent.com/turkerinal/bellek/main/INSTALL.md dosyasını izleyerek bellek'i kur.
```

Önceden bir şey klonlaman gerekmez: ajan [INSTALL.md](INSTALL.md)'yi okur, nelerin kurulup indirileceğini ve açılacağını önce söyler, tek komutla (`bin/bellek setup ...`) kurar, doğrular ve isteğe bağlı özellikleri (gerekirse alternatif LLM uç noktası, GitHub yedeği, yeni sürüm bildirimi) sorar. Aynı dosya GitHub'da: https://github.com/turkerinal/bellek/blob/main/INSTALL.md

### Elle kurulum

```bash
git clone https://github.com/turkerinal/bellek.git ~/bellek-projects/bellek                  # kaynak; vault'a değil
~/bellek-projects/bellek/bin/bellek setup "$HOME/bellek-vault" --projects "$HOME/bellek-projects"
cd ~/bellek-vault && claude                                                                        # ya da: opencode — her projede çalışır
```

Terminalde bayraksız `bellek setup` (ya da `--sihirbaz`) kurulum sihirbazını açar: önce dili sorar (Türkçe, English
ya da adını yazdığınız başka bir dil; ajanlar sizinle o dilde konuşur), sonra işletim sistemini tanır (Linux, Windows,
macOS; git, Python, kurulu ajan CLI'leri ve o sisteme özgü notlar), en sonda **Enter** ile varsayılanlarla kurar ya da
`o` ile tek tek özelleştirmenizi sağlar. Ajanlar ve betikler sihirbazı görmez (terminal yok ya da bayrak verildi);
dili `--dil tr|en|<dil adı>` ile verirler, sihirbazı tamamen kapatmak için `--sorusuz`.

`setup` üç özelliği bayrak gerekmeden varsayılan olarak açar (hepsi hata anında fail-open çalışır): yerel CPU vektör araması (diskte ~451 MB / 0,44 GB; kapatmak: `--no-vektor`), giriş yapılmış OpenCode veya Claude Code oturumunuzla anahtarsız gece LLM denetimi (gece başına en çok 20 CLI çağrısı; kaldırmak: `bellek gece kaldir`, kurulumda atlamak: `--no-gece`) ve OpenChamber/OpenCode kuruluysa önerilen ayarları kurma (çakışan üç araç kapalı, sıcak tutma ve sıkıştırma [docs/cache.tr.md](docs/cache.tr.md)'deki gibi; yedekli; güncellemeden sonra ve oturum başında yeniden bakılır, sonradan kurulan da yakalanır; sizin sonraki değişikliğiniz korunur; görmek/geri almak: `./bellek openchamber`, atlamak: `--no-openchamber` ya da `BELLEK_OPENCHAMBER=0`). bellek yalnız kasa klasöründe açılan ajan CLI'sinde çalışır; kullanıcı genelindeki CLI ayarlarına bir şey eklenmez (0.107.0'dan beri). Eski `--vektor` ve `--gece` bayrakları uyumluluk için kabul edilir.

Hedef verilmezse `setup` vault'u `~/bellek-vault`'a kurar (içinde bulunduğunuz vault'u, `~/.config/bellek/config.json`'daki
vault'u ya da eski kurulumun `~/bellek` vault'unu yeniden kullanır), proje çalışma
klasörünü yanına `~/bellek-projects/` olarak kurar ve ikisini `~/.config/bellek/config.json`'a yazar.
`~/bellek-vault` dolu ve vault değilse durur. Başka yer: `bellek setup <klasör> [--projects <klasör>]`;
proje klasörü istemezseniz `--no-projects`. Ajanlar hedef verilmeyen kod/proje işini
`bellek projects dir` klasöründe yapar; kod vault'un içine konmaz (indeks, git, yedek ve gizli bilgi
taraması vault'u kapsar).

`setup` motoru `<vault>/.bellek/motor/` içine kopyalar. Claude Code kancası `$CLAUDE_PROJECT_DIR`
ile, OpenCode eklentisi kendi konumundan vault'u bulur: klasör taşınsa/klonlansa da çalışır.
Yerleşik `bellek` ve `bellek-doktor` skill'leri `.claude/`, `.agents/`, `.opencode/`
skill klasörlerine yazılır. Obsidian notlarınızı vault'a koyabilirsiniz (aranır); `pinned/`
altındaki dosyalar her oturumun kartına girer.

`bin/bellek` kurulumsuz çalışır; isterseniz `pip install .` (ya da `-e .`) ile `bellek` komutu olur.
Diğer hostlar: `--host codex` (`.codex/hooks.json`; Codex'te `/hooks` ile güven onayı),
`--host opencode` (`.opencode/plugins/bellek.js`, 1.x ve 2.x API), `--host hermes`.

Antigravity CLI, OpenChamber ve diğer host ayrıntıları: [Hosta özel kurulum](#hosta-özel-kurulum).

## Neden

Ajan hafızası iki yoldan bozulur: model ne yazacağını unutur (hafıza boş kalır) ya da her şeyi
yazar (hafıza kendi yankısıyla dolar). `bellek` ikisini de **makine kapısına** bağlar, modele
bırakmaz:

| Sorun | `bellek`'in cevabı | Test |
|---|---|---|
| Hafıza sessizce kaybolur | Tek yazar (`flock`), atomik tek dosya, yerinde düzenleme yok | 8 paralel yazma: kayıp 0, yarım dosya 0 |
| Model kendi enjeksiyonunu geri yazar | Son 24 saatte enjekte edilen metin otomatik yolda reddedilir | `injection_echo` bandı |
| "Kaynak var" der ama yoktur | Her kayıt kaynak taşır; dosya alıntısı yazma anında **birebir** doğrulanır | sabit literal / bulunmayan alıntı reddi |
| Kaynak silinir, iddia kalır | Kayıt silinmez, `missing` olur, güveni ve sırası düşer | `stale` bandı |
| Eski bilgi döner | `supersedes` zinciri; eski dosyaya dokunulmaz, geçerlilik hesaplanır | `superseded` bandı |
| Proje bilgisi sızar | `scope` = proje kimliği; kapsam dışı kayıt hiç dönmez | `scope` bandı |
| Ajan dosyayı elle düzenler | `PreToolUse` kapısı vault'taki authored yolları **reddeder** | kanca testi |
| Ajan "çalışıyor" der ama testi koşmamıştır | Geliştirme modu: kod son testten sonra değiştiyse tur sonunda bir kez hatırlatır | `test_gelistirme` |
| Ajan iş bitirip kaydetmez | `Stop` bir kez engeller; yine yazılmazsa `SessionEnd` deterministik episode yazar | kanca testi |
| Model kendini "kullanıcı" sayar | `authored_by=user` yalnız kancanın yakaladığı gerçek kullanıcı mesajında alıntı bulunursa | `user_unverified` |
| Gizli bilgi hafızaya girer | API anahtarı / token desenleri reddedilir; `<private>…</private>` ayıklanır | `secret_detected` |
| Sessiz arıza | Her fail-open bir sayaç; `bellek status` kırmızıya döner | statik `except` denetimi |
| "Yedek var" ama çalışmaz | `bellek canary`: boş dizine aç, hash doğrula, yeniden kur, spot kontrol; kendi kırmızısını üretir | `--self-test` |

## Ölçüm (dürüst)

| Set | Kim yazdı | n | recall@5 | MRR |
|---|---|---|---|---|
| `tests/fixtures` (16 bant, donmuş + SHA-256) | motor yazarı | 49 | 1,000 | 1,000 |
| `tests/holdout` v1 (9 bant) | motoru görmeyen ayrı ajan | 65 | 0,892 | 0,892 |

Kendi setindeki 1,0 tek başına kanıt değildir; bu yüzden her eşik için **öldürücü test** vardır
(eşiği bozunca ilgili bant kırmızıya dönmek zorunda) ve kör bir holdout koşulmuştur. Holdout'ta
eşanlamlı (`paraphrase`) bandı **0,33**'tür: sözcüksel motorun yapısal sınırı. Karşılığı yazma
anında `--tag` eşanlamlıları. Ayrıntı: [`tests/holdout/README.md`](tests/holdout/README.md).

Canlı host kanaryası (Claude Code, araçlar kapalı, tek tur): vault'a yazılan, eğitim verisinde
olamayacak bir kelime modelin cevabında göründü — enjeksiyon gerçekten sistem tarafına giriyor.

## Hosta özel kurulum

### Antigravity CLI (`agy`)

`bellek setup` vault'a `.agents/hooks.json` yazar, `cd ~/bellek-vault && agy` ek adım istemez. Kanca ayrıntıları: [docs/hosts.tr.md](docs/hosts.tr.md).

### OpenChamber ile kullanım

**Uzun işleri sürdürme (OpenCode 2).** İşi normal bir cümleyle verin. Ajan `bellek_step` aracıyla
hedefi, doğruladığı ilerlemeyi ve sıradaki adımı aynı oturumda saklayabilir. Sıkıştırmada ve aynı
sohbette “devam et” yazınca bu bilgi geri gelir. Kayıt yerel oturum verisiyle birlikte silinir.
“Dur” veya “iptal et” kaydı temizler.

Ajan son araç çağrısında devam isterse başarılı turun ardından aynı sohbet otomatik sürer.
Her kullanıcı mesajı için en fazla üç ek tur açılır; bunlar model kotası kullanır. Aynı ilerleme
metniyle yeniden devam edilmez. Kesinti, hata veya araya giren başka bir araç devamı iptal eder.
Ajanın adımı kaydetmediği veya uygulamanın kapandığı durumda otomatik devam garantisi yoktur.
Aracı kapatmak için OpenCode ortamında `BELLEK_STEP=0` ayarlayın.

Vault klasörünü proje olarak açmak yeter; `.opencode/plugins/bellek.js` eklentisi kendiliğinden yüklenir. OpenChamber ya da OpenCode fark edilince bellek önerilen ayarları kendisi kurar (çakışan araçlar kapalı, sıcak tutma, sıkıştırma; yedekli): kurulumda, güncellemeden sonra ve oturum başında; `--no-openchamber` / `BELLEK_OPENCHAMBER=0` atlar. `./bellek openchamber` durumu, yedeği ve önerileri gösterir; `./bellek openchamber --uygula` her şeyi (sizin değişiklikleriniz dahil) ve yabancı araçlı skill kurallarını uygular. Ayrıntılar: [docs/hosts.tr.md](docs/hosts.tr.md).

- **Önbellek, sıcak tutma ve sıkıştırma (barındırılan sağlayıcılar dahil):** önerilen ayarlar ve ölçümler [docs/cache.tr.md](docs/cache.tr.md)'de.
- **Sesli okuma (Türkçe, isteğe bağlı):** [bellek-extra](docs/extra.tr.md)'daki `ses` paketi yerel EMA Lightning sesini kurar (`./bellek extra goster ses`).

## Ek paketler (isteğe bağlı)

İsteğe bağlı eklentiler ayrı, herkese açık [bellek-extra](https://github.com/turkerinal/bellek-extra) deposunda birikir; oradan hiçbir şey kendiliğinden kurulmaz. Şu an içinde:

- **OpenChamber kota uzantıları:** bir LLM sağlayıcı hesabının ya da Antigravity CLI'nin (`agy`; Gemini ve Claude/GPT havuzları, 5 saatlik ve haftalık) kotasını Kullanım sayfasında kullanılan yüzde olarak gösterir.

`./bellek extra liste` paketleri listeler, `goster <ad>` birini gösterir, `kur <ad>` projeler klasörüne kopyalar; ajan paketin `AGENTS.md` dosyasını yalnız senin onayınla uygular. Katalog vault'ta not olarak durur (`.bellek/extra/`), oturum kartına girmez. Mesajın bir paketin tetik sözcükleriyle eşleşirse bellek oturumda bir kez tek satırlık öneri ekler (ağ kullanmaz; kurulu paket önerilmez). Ayrıntı: [docs/extra.tr.md](docs/extra.tr.md).

## Dar sudo yetkisi (`bellek yetki`)

İsteğe bağlı: ajan sabit bir bakım komutu listesini şifresiz, her seferinde senin onayınla çalıştırabilir. Bkz. [docs/sudo.tr.md](docs/sudo.tr.md).

## Üç onay düzeyi, Telegram'dan da (`bellek iste`)

Ajan işlerinin çoğu onay istemez, geri alınabilir ama geniş etkili işler tek dokunuş ister (otonom modda, yeni kasaların varsayılanı, sorulmadan yapılır), yalnız geri alınamayan yıkıcı işler sorulur: ekranda tek onay, Telegram'da rastgele 4 haneli kod. Düzeyler OpenCode'da, Claude Code'da, agy'de ve Telegram'da aynıdır:

| Düzey | Kapsamı |
|---|---|
| Onaysız | okuma, proje içi düzenleme, test, yerel commit ve dal işleri, hafıza yazma, vault senkronu, kendi GitHub hesabının deposuna olağan `git push`, geçici, yeniden üretilebilir test ya da git'in geri getirebildiği dosyaları, komutun çalıştığı proje klasörünün içindekileri ve proje klasörünün `tmp/` altını silmek |
| Tek dokunuş | geri alınabilir ama geniş etkili: başkasının deposuna gönderim, `gh release create/upload/edit`, `gh repo fork/rename/archive`, `gh workflow …`, gizli depo açan `gh repo create`, vault'ta git işlemleri, `commit --onayla`, öneri kararları, cihaz ve otomatik senkron ayarı, resmi depodan paket. **Yeni kasalarda sorulmadan yapılır**: komut kapıdan doğrudan geçer (otonom mod; sorulması için `setup --otonom kapali` ya da `./bellek otonom kapat`) |
| Yıkıcı (PIN düzeyi) | root komutu (ajan çalıştırmaz: root olarak yalnız `bellek yetki` kataloğu çalışır), geri alınamaz silme (proje dışındaki tek dosya, hedefi belirsiz silme, SSH ile silme, `DROP TABLE` ve benzeri), paket yayımlama (`npm publish`, `twine upload`), uzaktaki geçmişi yeniden yazan ya da silen gönderim, depo silmek ya da görünürlüğünü değiştirmek, sırrı ya da vault içeriğini dışarı göndermek, ödeme, onay sisteminin kendisini gevşetmek (`policy.json`, ajan kancaları, `is izin`, `cihaz yonetici-ol`, `cihaz ozel ac`) |

Ajan `./bellek iste --neden "<neden>" -- <komut>` ile sorar; ekrandan ya da Telegram'dan yanıtlarsın, bellek gösterdiği komutu aynen ve bir kez çalıştırır. Yıkıcı iş ekranda uyarıyla tek onaydır; Telegram'da bellek'in sohbetine gönderdiği rastgele 4 haneli kodu ister. Hiçbir yerde PIN kurulmaz (sabit PIN 0.105.0'da kaldırıldı). Telegram onayı isteğe bağlıdır ve varsayılan kapalıdır: `./bellek uzak-onay kur` ile açılır, [bellek-extra](https://github.com/turkerinal/bellek-extra)'daki telegram-yonlendirici 0.8.0 ya da sonrası (PIN düzeyindeki işler için 0.10.0) gerekir. Bkz. [docs/uzak-onay.tr.md](docs/uzak-onay.tr.md). Onayla'ya basacak kimse yoksa (SSH ile sunucu, ajanın uzak kipi, kendi ajanın) `./bellek otonom ac` (ya da `--pin`) bu işleri sormadan yaptırır.

## Varsayılan düzen

```
~/bellek-vault/                vault — ikinci beyin (Claude Code / OpenCode burada açılır)
├── notes/ pinned/ current/ …  hafıza
└── .bellek/motor/             çalışan motor (korumalı; kancalar bunu çağırır)
~/bellek-projects/             varsayılan proje çalışma klasörü (vault dışında)
└── bellek/                    motorun geliştirme deposu (git) — düzenlenebilir
```

Motoru geliştirmek: `~/bellek-projects/bellek/` içinde düzenle → `python3 -m unittest discover -s tests -t .`
→ vault kökünde `./bellek update` (kaynak `.bellek/motor/SOURCE`'tan okunur; duman testi başarısızsa geri alır).

## Kasa klasörünün adı

Yeni kurulumlar kasayı `~/bellek-vault`'a koyar. Hâlâ eski varsayılan `~/bellek`'te duran kasa orada çalışmayı sürdürür
ve yerinde güncellenir; `setup` ikinci bir kasa açmaz. 0.80.0-0.103.0 sürümlerindeki kendiliğinden taşıma 0.104.0'da
kaldırıldı.

## Geliştirme modu

Ajan bir git deposunda ilk kez kod dosyası düzenleyince kendiliğinden açılır: kısa bir önce-test protokolü ve tur sonu test hatırlatması. Kapatmak: `BELLEK_GELISTIRME=0`. Bkz. [docs/development-mode.tr.md](docs/development-mode.tr.md).

## Kullanım istatistiği

`./bellek istatistik` gerçekte kullanılan model ve akıl yürütme eforunu, token miktarını, her havuzun bildirdiği kotayı ve her model değişiminin kanıta dayalı nedenini özetler. Tur sonunda hostun kendi yerel kaydından (Claude Code, Codex, OpenCode 2) toplanır; ek model çağrısı yok, sohbet metni yok. Bkz. [docs/usage-stats.tr.md](docs/usage-stats.tr.md).

## Değişiklik incelemesi

Bir değişikliği taze bağlamda incelemek için `./bellek devret --review` yalnız tanımı, diff'i ve test sonuçlarını (oturum geçmişi ve hafıza kartı olmadan) salt okunur bir ajana verir; yanıt BLOCKING / NON-BLOCKING / TESTS MISSING / `VERDICT: PASS|FAIL` biçimindedir. Bkz. [docs/review.tr.md](docs/review.tr.md).

Paralel geliştirme için `./bellek devret --mode yaz --worktree --cwd PROJE --to claude,agy --pay "claude=uygulama" --pay "agy=testler" "ortak görev"` kullanın. `PROJE`, `bellek projects dir` altında güvendiğiniz temiz bir Git proje kökü olmalı. Ajanlar ayrı dal ve klasörlerde çalışır, Git verilerini paylaşır. İş kimliğiyle sürdürün (`--mode yaz --devam dv-…`). Birleştirme öncesi her dalı ve commit edilmemiş dosyaları inceleyin; birleştirme ve temizlik size aittir.

## Zamanlanmış görevler

`bellek zamanla` bir ajan istemini arayüz gerekmeden zamanında çalıştırır: Linux'ta systemd kullanıcı zamanlayıcısı, Windows'ta Görev Zamanlayıcısı, macOS'ta launchd. Çalışma kasada başsız olur (`--yaz` verilmezse salt okunur), sonucu episode olarak kaydedilir.

```bash
./bellek zamanla ekle sabah-ozet --istem "Dünkü kayıtları ve açık görevleri özetle" --saat 08:30 --ajan claude
./bellek zamanla liste
./bellek zamanla calistir sabah-ozet
./bellek zamanla sil sabah-ozet
```

İş listesi cihazda durur (`~/.config/bellek/zamanla.json`), kasaya girmez. Ajan oturumundan `--yaz` iş eklemek onayınızı ister.

## Güncelleme ve hatalar

- **Yeni sürüm:** ajan oturum başında, isteğini yerine getirmeden önce güncellemeyi önerir ve ısrar eder; onay verirsen `./bellek guncelleme uygula` ile günceller (klonda etiketleri çekip en yüksek `vX.Y.Z` etiketine ilerletir, imzalı etiketi doğrular, fark özeti gösterir; vault'ta `./bellek update`, ardından `./bellek doctor`) ve isteğine döner. Onayın olmadan hiçbir şey kurulmaz. Kapatmak: `bellek guncelleme kapat`.
- **Hatalar:** iç hata yerelde kaydedilir; ajan önce çözmeyi dener, `bellek hata bildir <id>` senin göndereceğin, kişisel bilgisiz bir issue taslağı basar.

Ayrıntılar: [docs/updates-and-errors.tr.md](docs/updates-and-errors.tr.md).

## Vektör araması (`bellek vektor`)

`bellek setup` ile varsayılan olarak kurulur (atlamak: `--no-vektor`; ayrıca `./bellek vektor kur`): küçük bir yerel CPU gömme modeli ekler (~232 MB venv + ~219 MB model ≈ 451 MB / 0,44 GB disk); farklı sözcüklerle sorulan soru da bulunur (kör test: kanca recall@5 0,58 → 0,75). Kullanılamazsa sözcüksel aramaya düşer. CPU her zaman varsayılandır ve GPU kurulumda önerilmez; isteğe bağlı elle GPU (`./bellek vektor kur --gpu`) ve ölçülen bedeller: [docs/vector-search.tr.md](docs/vector-search.tr.md).

## Gece LLM denetimi (`bellek gece`)

`bellek setup` ile varsayılan olarak açılır (atlamak: `--no-gece`; sonradan `./bellek gece kur`): giriş yapılmış **OpenCode** veya **Claude Code** oturumunu otomatik algılar (API anahtarı gerekmez; ikisi de girişliyse `opencode → claude` yedek zincirini kendiliğinden kurar; `agy` kullanılmaz; `--cli opencode|claude [--model <model>]` ile zorlanabilir), `~/.config/bellek/` altında `0600` ayar ve günlük `03:30` zamanlayıcı kurar (Linux'ta `systemd --user`, Windows'ta Görev Zamanlayıcısı, macOS'ta launchd LaunchAgent; kurulamazsa elle çalıştırma yönergesi); kancalar susturulur (`BELLEK_KANCA=0`) ve abonelik kotası gece başına varsayılan 20 CLI çağrısıyla sınırlanır. Kayıt metinleri aynı sağlayıcıya gider; başarısız koşu sonraki oturum kartında görünür (`./bellek gece durum`, kapatmak: `./bellek gece kaldir`). Bir hesap ya da model düşse de çalışsın diye sıralı yedek listesi verilebilir: `./bellek gece kur --zincir "opencode:hesap1/model, opencode:hesap2/model, claude:sonnet"` kurulumda her halkayı bir kez sınar; gece düşen halka (hata, zaman aşımı, boş ya da ayrıştırılamayan yanıt) işi sıradakine verir, çalışan halka gecenin kalanında kullanılır, `gece durum` hangi halkanın çalıştığını ve hangisinin düştüğünü gösterir. Aynı gece koşusu `doctor` uyarılarından güvenle düzeltilebilenleri de düzeltir: dosya kaynağı değişen kayda güncel dosyadan harfi harfine yeni alıntı bulunur (dosyada aranır, ikinci çağrıyla doğrulanır) ya da onu tümüyle karşılayan daha yeni kayıt varsa arşivlenir; pinned dosyadaki bayat `Durum (tarih):` paragrafı son kayıtlardan yeniden yazılır (sürüm/test sayısı yok, boyut tavanı, ikinci çağrıyla doğrulama). Linux'ta 12 saat sonra ikinci bir bakım turu (`bellek-bakim.timer`) yalnız kart ve doktor onarımlarını yineler; `./bellek gece bakim --kapat` kaldırır. Düzeltilemeyen uyarılar `gece durum`da ölçüm zamanıyla listelenir (`--tazele` şimdi ölçer). Özel OpenAI uyumlu uç nokta alternatif olarak sürer: `./bellek gece kur --base <URL> [--model <model>] --key-env <ENV>|--key-file <YOL>|--provider <hesap>`.

## Günlük kullanım

`bellek --help` komutları gruplar hâlinde listeler (günlük olanlar kısa açıklamalı); `bellek --help-all` bütün
komutları açıklar, `bellek <komut> --help` seçenekleri gösterir. Önceki çağrılar aynen çalışır.

```bash
bellek write --kind preference --text "Kullanıcıya dostum diye hitap edilir." \
  --source-type user --ref conv:2026-11-12 --quote "bana dostum de" --authored-by user \
  --entity kullanici --attribute hitap --tag hitap --tag ünvan
bellek recall "hitap" --explain          # neden döndü: terimler, r_idf, kapı, boost
bellek recall "sunucu portu" --as-of 2026-03-01T00:00:00Z   # o tarihte geçerli olan
bellek task add "Holdout v2 üret" --due 2026-11-20
bellek task done <id>
bellek show <id> [@kısa ...]                         # en çok 10 kimlik tek çağrıda; verilen sırayla, yinelenen bir kez (S-89)
bellek show @kısa --detay                            # ham üst bilgi, kaynak özeti, alıntı ve geçmiş; --json değişmedi
bellek proposals show <id> --detay                  # kanıt özetlerini de göster
bellek write --kind preference --text "<tercih>" --session <oturum> --user-quote "<kullanıcının kendi sözleri>"
bellek dispute <id> --reason "yanlış ölçüm"          # dosya değişmez, karar kaydı yazılır
bellek card                                           # oturum kartını gör
bellek card --breakdown [--short-ids off]             # kartın karakter dökümü: önek/kimlik/metin payı (S-88/S-107)
bellek recap --days 7                                 # son olaylar
bellek prefs ekonomik                                 # normal | ekonomik | manuel
bellek prefs --short-ids off                          # kart ve kanca bağlamında kısa kimlik [@xxxx] (varsayılan açık; show/dispute/archive/restore/unut/task çözer)
bellek prefs --dikkat off                             # oturum kartındaki bekleyen dikkat satırını kapat (varsayılan açık; ya da prefs.json'da `"dikkat": false`)
bellek prefs --reply-language Turkish                 # yanıt dili kartın ilk satırı olur, soru başka dilde olsa da uyulur (`off` kaldırır; ayar yoksa `reply-language`/`yanit-dili` etiketli tercih/ders kullanılır)
bellek gece kur|durum|kaldir|bakim                    # gece LLM denetimi (OpenCode/Claude Code oturumu ya da --base uç nokta; ~/.config/bellek/ 0600; systemd / Görev Zamanlayıcısı / launchd)
bellek gece ozet-model claude:claude-haiku-5-5        # yalnız kart özetleri için ayrı, hızlı model (opencode, claude ya da riski size ait olmak üzere agy; `-` sıfırlar)
bellek update --check && bellek update                # gömülü motoru yenile (başarısızsa geri alır)
bellek rollback
bellek doctor && bellek status
bellek istatistik --gun 7 --donem gun               # model, gerçek efor, token, kota ve model değişim nedeni (yerel, anonim)
bellek ders denetle [--baseline-yaz]                  # aktif derslerin test/kural kanıtı denetimi (isteğe bağlı eşleme: .bellek/ders-esleme.json; temel çizgi: .index/ders-baseline.json)
bellek karar denetle                                  # aktif kararlarda eksik komut, bayrak, dosya yolu, S-NN tasarım kaydı veya sürüm denetimi (salt okunur)
bellek backup && bellek canary <arşiv>
```

`bellek status` son 7 günün açık ve çözülen olaylarını eskilerden ayırır. Açık yerel iç hatalar yaşından bağımsız sayılır.
Açık arıza veya kritik senkron sorunu kırmızı, senkron uyarısı veya doctor eşiğini aşan bayatlık sarı, diğer durumlar yeşildir.
`--detay` geçmiş istatistikleri gösterir. `stale_oran` ve `proposals_open` günlükteki son geçerli ölçümlerdir.
Bildirim için `bellek status --json` çıktısından yalnız `pano` nesnesini alın. Ölçüm yoksa `bayat_oran` ve `oneriler` null olur.
Üst düzey `senkron` hedef ve hata metni içerebilir.

Kayıt türleri: `fact`, `preference`, `procedure` (+`skill`), `decision`, `episode`,
`lesson` (`--pattern`, `--why-wrong`: anti-hafıza), `task` (`open|done`, `--due`).

`--private` kayıtlar karta girmez ve gece LLM turlarına hiç gönderilmez; kimlik, IBAN ve kart numarası tarayıcıda reddedilir.

## GitHub'a yedek / çok cihaz

`./bellek github kur` vault'u **gizli** bir GitHub deposuna yedekler ve cihazları kendiliğinden senkronlar; `./bellek gizlilik` her gönderimden önce gizli bilgi arar (`bellek gizlilik --path <dizin>` vault gerekmeden herhangi bir git deposunu tarar). Bkz. [docs/github-backup.tr.md](docs/github-backup.tr.md).

Yalnız cihazda duranlar (cihaz kimliği, `~/.config/bellek`, Telegram belirteci ve eşleşmesi, MCP girişleri ve
kayıtları, elle eklenen skill'ler, kasaya bağlı projelerin gönderilmemiş işi) kasanın içinde, `cihaz-yedek/`
altında düz dosya olarak taşınır (S-134: tek gizli uzak depo; parola, ayrı yedek ya da ek komut yok): `bellek sync`
onları toplar, yeni cihazda kasayı klonlayıp `./bellek setup` çalıştırınca yerlerine konur. Öbür projeler yalnız
listelenir, kopyalanmaz. Bkz.
[docs/github-backup.tr.md](docs/github-backup.tr.md#cihaz-yedeği).

Birden çok cihaz tek bir yönetici cihazla aynı vault'u paylaşabilir (S-128): `bellek cihaz tanit --ad <ad>` her
cihaza ad verir, `bellek cihaz yonetici-ol` (kendi terminalinde onayınla) sürekli açık cihazı yönetici yapar ve o
andan sonra gece LLM denetimi, bakım ve motor güncellemesi yalnız orada çalışır. `bellek cihaz mod dalli` öbür
cihazları yöneticinin birleştirdiği kendi `cihaz/<id>` dallarına geçirir. Yönetici seçene kadar hiçbir şey
değişmez. Yöneticide `bellek sync --zamanlayici kur [--aralik 5]` birleştirme zamanlayıcısını kurar (varsayılan her
10 dakikada); bkz. [docs/github-backup.tr.md](docs/github-backup.tr.md#birden-çok-cihaz-bir-yönetici).
`bellek task add --cihaz <ad>` bir cihaza iş bırakır.
`bellek is ver <cihaz> --baslik "…" -- <komut>` kasa üzerinden başka bir cihaza iş verir, sonuç aynı yoldan döner
(S-135); bir cihaz komut işini yalnız `bellek is izin` ile verdiğin ölçüde çalıştırır (varsayılan: kapalı).

## Mimari

Notlar değişmez Markdown dosyalarıdır; SQLite indeksi atılabilir, notlardan yeniden kurulur. Düzen, modüller ve sıralama: [docs/architecture.tr.md](docs/architecture.tr.md). Kararlar: [docs/DECISIONS.md](docs/DECISIONS.md).

## Test

```bash
python3 -m unittest discover -s tests -t .        # ~1240 test, ~2 dk
python3 scripts/fixture_run.py                     # donmuş fixture, bant kırılımı
python3 scripts/fixture_run.py --no-manifest --corpus tests/holdout/corpus.json --cases tests/holdout/cases.json
python3 scripts/kurulum_sinama.py                  # temiz HOME uçtan uca kurulum sınaması (ağsız, adım adım PASS/FAIL)
```

## Bilinen sınırlar

- **Her dil, her yazı.** Kayıtlar kullanıcının kullandığı dilde yazılır ve aranır; hiçbir şey Türkçeyle sınırlı
  değildir. İngilizce, Almanca, Rusça, Arapça, Hintçe, Bengalce, Tamilce, Tayca, Khmerce, Birmanca, Çince, Japonca,
  Korece ve Vietnamcada uçtan uca denendi (`tests/test_cok_dilli.py`, `tests/test_coverage.py`). Hafif ek budama yalnız
  Türkçe içindir: başka dillerde çekimli biçim (çoğul, hâl eki) kaydedilen biçimle eşleşmeyebilir. Boşluksuz yazılar
  (Çince, Japonca, Korece, Tayca, Lao, Khmer, Birmanca) karakter ikililerine bölünür; metindeki her sözcük bulunur.
  CLI'nin kendi iletileri şimdilik Türkçe.
- Salt sözcüksel arama (çevrimdışı ya da `--no-vektor` ile kurulumda) eşanlamlı ve çapraz dil sorgularda zayıftır
  (holdout `paraphrase` 0,33). Yerel CPU vektör araması (`setup` ile varsayılan açık, ya da `./bellek vektor kur`)
  bunu büyük ölçüde kapatır; `bellek recall`'da boş dönmesi gereken sorgularda daha sık sonuç döndürür (kör v3:
  10 vakadan 4'ü).
- `PreToolUse` kapısı dosya araçlarını durdurur; ajan `bash` ile vault dosyasına yazarsa bunu
  önleyemez (`doctor` yetim/geçersiz not olarak görür). Gerçek sınır işletim sistemi izinleridir.
- `authored_by=user` doğrulaması kancanın yakaladığı mesajlara dayanır; kanca yoksa yalnız
  etkileşimli terminal geçer.
- Hermes adaptörü host API sözleşmesiyle test edildi; canlı kanarya
  koşulmadı. Claude Code, OpenCode, Codex ve agy (Antigravity CLI 1.5.14) gerçek host + gerçek modelle
  canlı doğrulandı (Codex ayrıca yerel sahte modelle istek gövdesi düzeyinde).
- Geliştirme modu (S-96) Claude Code 2.1.330 ve OpenCode 2.3.2'de canlı doğrulandı; Codex ve agy'de yalnız
  sözleşme testiyle.
- Windows 11: tüm test takımı geçer, gece Görev Zamanlayıcısı görevi uçtan uca doğrulandı. Claude Code kancaları
  Git Bash ister; vektör araması çalışır (yerel `127.0.0.1` taşıması; Visual C++ çalışma kitaplığı gerekir,
  `setup --vcredist` / `vektor kur --vcredist` kurar); `yetki` ve NTFS izin denetimi yoktur. Gece görevi yalnız kullanıcı oturumu açıkken
  çalışır. macOS (launchd) yalnız birim testleriyle sınandı; gerçek bir Mac'te koşulmadı.
- Sayıların çoğu `PROVISIONAL`'dır; gerçek kullanımın ilk aylarında "gerçek vaka" defteri tutulup
  fixture'a eklenmelidir.

## Lisans

bellek, **GNU Affero Genel Kamu Lisansı v3.0 ya da sonraki sürümleri** ([LICENSE](LICENSE)) ve
[NOTICE](NOTICE) dosyasındaki ek atıf şartlarıyla özgür yazılımdır. Kısaca:

- **Olduğu gibi kullanmak**, kişisel olarak, şirket içinde ya da bulut hizmeti olarak, serbesttir; sizden bir şey
  istemez.
- **Değiştirilmiş bir sürümü paylaşırsanız**, dağıtarak ya da ağ üzerinden kullanıcılara sunarak, kaynak kodunu aynı
  lisansla yayımlamanız, değiştirildiğini belirtmeniz ve
  `Based on bellek — https://github.com/turkerinal/bellek` atfını korumanız gerekir.
- **Ücret yoktur.** Geliştirmelerinizi bu depoya katkı olarak göndermeniz memnuniyetle karşılanır:
  [CONTRIBUTING.md](CONTRIBUTING.md).

## English

Bu README'nin İngilizce sürümü: [README.md](README.md).

## Ortak MCP ve skill'ler

Kasa kökünde "bellek ortak" eksikleri gösterir. "bellek ortak --uygula" eksik tanımları ekler.
OpenCode, Claude Code, agy, Codex ve yapılandırılmış Hermes profili kapsanır. Kaynakta kapalı
MCP kapalı eklenir. Claude'da bu tanım yalnız o kasaya aittir. Mevcut ayarlar korunur. OAuth
sunucuları hesap bilgisi olmadan kapalı eklenir. Kullanmak için ilgili CLI'da giriş yapın.
Taşınabilir kullanıcı skill'leri yerel izinler değişmeden bağlanır. Bir araçtaki yasak diğer
araçlara taşınmaz. Tümü için dışlama ayarı ~/.config/bellek/ortak.json içindeki haric_mcp
ve haric_skill listeleridir. Codex TOML için Python 3.11+ veya tomli, mevcut Hermes YAML
ayarları için PyYAML gerekir. Okunamayan dosyalara dokunulmaz.
