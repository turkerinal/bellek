# Tez–antitez turu — 2026-12-06

Yöntem: her iyileştirmede bir taraf tasarım yazar (tez), öteki saldırır (antitez: arıza kipleri, güvenlik,
gerileme, daha basit seçenek), sonra sentez. Roller dönüşümlüdür: **agy** (Gemini, `agy-alt` sarmalayıcısı,
tek seferde bir çağrı) ve **Opus** (Claude Opus; baş mühendis ve taze bağlamlı `claude -p` alt ajanları).
Uygulamadan sonra karşı taraf farkı inceler; her commit öncesi tam test takımı yeşil.

## 0. Denetim (Opus) — kanıtlı sorun listesi

Ölçüm: `main` 2c36911 (0.63.3), 1630 test yeşil; canlı vault `bellek doctor`, `log/counters.jsonl`, systemd birimleri.

| # | Sorun | Kanıt | Öncelik |
|---|---|---|---|
| P1 | Ajanın kendi **küresel** kancasını kaldırması engellenmiyor: kapı yalnız vault içi yolları korur, `~/.gemini/config/hooks.json`, `~/.claude/settings.json`, `~/.codex/hooks.json`, `~/.config/opencode/plugins/bellek.js` vault dışıdır → `outside_vault` İZİN | `gate.decide_with` (`rel is None` → permit); açık görev "agy kapısı ~/.gemini" | yüksek (güvenlik) |
| P2 | Ajan yazımlarının en sık red nedeni `--topic` yanlış türde: son 2 haftada 25 red (19'u `fact`); ajan her seferinde yeniden denemek zorunda | `counters.jsonl` `write_rejected code=topic`; `schema.py` `topic yalnız preference/lesson kaydında` | orta (ergonomi, token) |
| P3 | İkinci en sık red `source.quote_not_found` (23, ajan `fact`); hata iletisi ajana alıntının dosyada nerede saptığını söylemiyor | `counters.jsonl`; `vault._finalize_source` | orta |
| P4 | `bellek gizlilik` yalnız vault'u tarar; proje depoları push öncesi taranamıyor (`push_check` zaten her git kökünü kabul ediyor) | açık görev; `cli.py` `cmd_gizlilik` | orta |
| P5 | Kabuk kapısının atlatma aileleri tek paragraf (S-46); aile başına fixture ve "hangi kipte durur" kaydı yok | açık görev; `INCELEME-2026-12-01` §1.7 (v0.104.1 git geçmişinde) | orta |
| P6 | `destructive`/`external_comm`/`payment` eksenlerinin canlı çağıranı yok; `rm -rf ~`, `curl -d @.env` sessiz | S-20; açık görev "çıkış sınırı … gölge kipte ölç" | orta (önce gölge ölçüm) |
| P7 | Vault verisi: bayat kaynak oranı %13.5, süpersede zinciri ≥5, kart taşıyor | `bellek doctor` | kullanıcı/gece işi (kod değil) |

P7 kod sorunu değil (veri bakımı, gece denetimi ve kullanıcı kararı); bu turda ele alınmadı.

## 1. P1 — Küresel köprü kapısı (tez: agy, antitez: Opus; uygulama: Opus; inceleme: agy)

**Tez (agy, gemini-4-neon-medium).** `DEFAULT_POLICY`'ye ev-göreli `protected_home` listesi ekle
(`~/.claude/settings*.json`, `~/.gemini/config/hooks.json`, `~/.gemini/settings.json`, `~/.codex/hooks.json`,
`~/.codex/config.toml`, `~/.config/opencode/plugins/bellek.js`); `gate.decide_with` vault dışı hedefte bu listeye
baksın, eşleşen her yazma RET; `policy_sha256` kapsar; `fail_closed` ve `shellgate._add_destructive` de bilsin.

**Antitez (Opus).** (1) Sürtünme: `~/.claude/settings.json` kullanıcının bütün ayarlarını taşır; ajandan "şu izni
ekle" istemek her seferinde RET olurdu. Bu makinede küresel Claude köprüsü kurulu bile değil: kurulmamış köprü için
koruma saf maliyet. (2) `policy.json`'a yeni alan eklemek bütün vault'larda `policy_gaps` uyarısı ve şema yüzeyi
doğurur; köprü dosyaları kullanıcıya göre değişmez, kurulumun yazdığı yoldan türetilmeli. (3) Yalnız yol tabanlı
koruma `"disableAllHooks": true` gibi işareti silmeyen kapatmayı ayırt edemez — ama yol tabanlı tam RET de onu
yakalar; içerik duyarlı izin verirsek bunu ayrıca yakalamak gerekir. (4) Kasa kapısının saflığı: vault politikası
ile ev dosyaları ayrı kaygı; ayrı modül daha az gerileme riski taşır.

**Sentez (karar).** Ayrı modül `bellek/hosts/bridgegate.py`, `_pre_tool`'dan çağrılır; `policy.json` değişmez.
Koruma yalnız bellek girdisini ŞU AN taşıyan köprü dosyasında (kurulmamış köprü sürtünmesiz). Adanmış dosya
(`plugins/bellek.js`) her yazmada RET; paylaşılan JSON'da düzenleme benzetilir ve bellek kanca girdilerinin imzası
(yol + grup alanları + komut) bire bir korunuyorsa geçer; kabuk yazması RET; üst dizin yalnız silen/taşıyan komutta
ya da aynı adlı dosya kopyalanınca RET (`mkdir -p ~/.claude` geçer).

**Uygulama sonrası inceleme (agy, 12 bulgu; 12'si kabul, hepsi testli).** Yüksek: `env.BELLEK_KANCA=0` ve
`allowManagedHooksOnly` kancaları susturuyordu; Codex `config.toml` (`[features] hooks`) korumasızdı; agy
`write_file` `Append` ve `StartLine/EndLine` benzetimi yanlıştı; yem alan (`content` + gerçek `old_string`)
benzetimi yanıltıyordu; sembolik bağlı dotfiles'ta `rm -rf ~/.claude` geçiyordu; agy `edit_file`
(`Target/Replacement`) yanlış pozitifti; **önceden var olan açık:** komutta `*** Begin Patch` geçmesi kabuk kapısını
tamamen atlatıyordu (`rm notes/a.md # *** Begin Patch` vault'ta da geçiyordu) — düzeltildi. Orta: üst dizin
yanlış pozitifleri, grup koşulu (`"if"`) imzada yoktu, BOM'lu dosyada yapı denetimi düşüyordu, aynı çağrı için
çelişkili `permit:true` + RET izi. Test: `tests/test_bridgegate.py` (23 test).

**Kalan tortu risk.** `bellek install --uninstall --global` bir bellek komutudur ve geçer; kabuk kapısı en iyi
çabadır (yorumlayıcı içinde çalışma anında kurulan yol yakalanmaz, S-46); `CLAUDE_CONFIG_DIR`/`XDG_CONFIG_HOME` ile
taşınmış yapılandırma kurulumun yazdığı yolu izler; `~/.gemini/settings.json` gibi kurulumun yazmadığı ayar
dosyaları kapsam dışı.

## 2. P2+P3 — Kayıt yazım ergonomisi (tez: Opus, antitez: agy; uygulama: Opus; inceleme: agy)

**Tez (Opus).** (A) `--topic` preference/lesson dışı türde reddedilmesin, etiket olarak saklansın ve bir not
basılsın. (B) `source.quote_not_found` iletisine ipucu: alıntının dosyada geçen en uzun başlangıcı, **dosyanın
devamından 60 karakter**, markdown farkı uyarısı; parça `secretscan` işaretlerse gösterilmez.

**Antitez (agy, gemini-4-neon-medium).** Kritik: dosya devamını göstermek `--ref`'i (yol sınırı yok) keyfi dosya
okuma kâhinine çevirir — önceki çıktıyı yeni `--quote` yaparak 60'ar karakter okunur; `secretscan` bölünmüş sırrı
ve kişisel veriyi yakalamaz. Yüksek: ipucu, dosyayı hiç okumamış ajana alıntı uydurtur (köken sahteciliği) ve
güvenilmeyen dosya metnini araç çıktısına taşır (dolaylı enjeksiyon). Yüksek: not stdout'a basılırsa `--json`
bozulur; yazım reddedilse de "saklandı" der. Yüksek: 8 MiB tavanında yanlış teşhis. Orta: `--topic` değeri etiket
sınırlarını (12 adet, 40 karakter) aşabilir; `_` ayıklaması snake_case'i bozar.

**Sentez (karar).** Dosya metni iletiye **hiç** girmez; ipucu yalnız meta bilgi: tavan uyarısı, ortak başlangıç
uzunluğu (≥12) ve ajanın **kendi** alıntısından sonraki 20 karakter, harf/Türkçe i/aksan farkı, markdown (`*`,
`` ` ``; `_` değil) farkı. (A) yalnız `SCOPE_RE`'ye uyan, ≤40 karakter ve etiket sınırına sığan değerde; not stderr'e
ve yalnız `written` sonucunda; aksi hâlde şema eskisi gibi reddeder. Şema katı kalır (CLI katmanı).

**Uygulama sonrası inceleme (agy, 5 bulgu, hepsi kabul).** Katlanınca boşalan alıntıda (`***`, yalnız birleşik
işaret) yanlış ipucu → en az 3 karakter şartı; `noop`'ta yanlış not → yalnız `written`; ters markdown ifadesi →
yansız ifade; yazma kilidi altında çift okuma → ortak önbellek; eksik sınır testleri eklendi. Test:
`tests/test_yazim_ergonomi.py` (14 test).

## 3. P4 — `bellek gizlilik --path <dizin>` (tasarım + uygulama: agy; antitez + inceleme: Opus)

Küçük iş olduğu için agy (gemini-4-neon-xhigh) tasarımı yanıtının başına yazıp aynı çağrıda uyguladı; Opus
tasarımı ve farkı birlikte eleştirdi.

**Tez (agy).** `--path` verilince vault aranmaz; `git rev-parse --show-toplevel` ile depo kökü taranır; başlıkta
yalnız dizin taban adı (ev yolu basılmaz); depo olmayan dizin, çıplak depo ve `.git` dizini çıkış 2 ("TEMİZ" asla);
`_git` çağrıları `vcs._env()` ile (çağıranın `GIT_DIR`/`GIT_WORK_TREE`'si taramayı başka depoya kaydıramaz) ve
`stdin=DEVNULL`; `ls-files` hatası "kısmi" sayılır; `--gonderilecek` için her depoda çalışan uzak çözücü.

**Antitez (Opus).** (1) Vault kipinde `senkron.resolve_remote` yerine yeni çözücüye geçmek kullanıcıya dönük iletiyi
(`bellek git remote <adres>` yönlendirmesi) kaybettirir: vault kipi eski çözücüde kalmalı. (2) `push_check`'in
depo-dışı varsayılan `ok` değeri `True`→`False`: doctor, GitHub kurulumu ve gönderim kapısı da kullanır; incelendi —
üçü de depo olmayan vault'a ulaşmaz ya da yalnız bilgi olarak saklar; fail-closed yön doğru, kabul. (3) Vault git
deposu değilken komut eskiden "git deposu değil" yazıp 0 dönüyordu, artık 2: davranış değişikliği, CHANGELOG'a yazıldı.
(4) `--path` + `--vault` reddi: başlatıcı `--vault` eklemiyor (doğrulandı), ret zararsız.

**Sentez.** (1) düzeltildi (vault → senkron çözücüsü, `--path` → genel çözücü); (2)–(4) kabul. Test:
`tests/test_gizlilik_path.py` (13 test, agy yazdı). agy'nin tam takım koşusunda 4 kırmızı yalnız sandbox
kaynaklıydı (çalışma ağacının `.git` dosyası sandbox dışını gösteriyor); Opus koşusunda tam takım yeşil.

## 4. P5 — Tortu risk kaydı + aile başına fixture (tez: Opus; antitez + uygulama: agy; inceleme: Opus)

**Tez (Opus).** `docs/RESIDUAL-RISK.md`: her atlatma **ailesi** için RR-n satırı (örnek, kabuk kapısının bugünkü
sonucu, arkada ne yakalar, karar); kural "yeni atlatma önce fixture, sonra düzeltme"; `tests/test_shellgate_rr.py`
her aileye bir test — yakalanmayan aile için "yakalanmıyor" iddiası (mandal: kapı onu yakalamaya başlarsa test
kırmızı olur ve tablo güncellenir). 10 aday aile.

**Antitez (agy, gemini-4-neon-xhigh).** Üç aday yanlış: değişken birleştirme (RR-1), açık hedefli arşiv araçları
(RR-7) ve tek satırlık "betik yaz + çalıştır" zaten engelleniyor; `bellek install --uninstall --global` için arkada
**hiçbir** güvence yok (vault dışı). Eksik aileler: izlenmeyen genişletmeler (`+=`, `${X:-…}`, ANSI-C), örtük
`cwd`'ye açılan arşiv (`tar -xf` `-C`'siz), `env -C`, gömülü yazıcılar (`awk >`, `sed w`), sert bağlar, `sh -c`
konumsal argümanlar, Bash olmayan kabuklar, köprü kapısının kabuk kör noktaları. "Yakalanmıyor" iddiası mandal
olarak yararlı ama yalnız `write_targets` değil `gate.decide` (+ köprü için `bridgegate.check`) ile birlikte
sınanmalı; satırlar aile düzeyinde kalmazsa bakım maliyeti büyür.

**Sentez.** agy'nin 18 aileli tablosu ölçümle yazıldı; Opus 9 örneği bağımsız ölçtü, hepsi tabloyla aynı.
"Önce fixture" kuralı yalnız düzeltme adayları için; kabul edilen sınırlar (yorumlayıcı içi kod, arka plan süreci)
kalıcıdır. Düzeltme adayları (RR-12 örtük `cwd` arşiv, RR-13 `env -C`, RR-16 `sh -c` konumsal) ve RR-9/RR-18'deki
"arkada hiçbir şey yok" boşluğu sonraki turlara aday. Test: `tests/test_shellgate_rr.py` (18 test).

## 5. P6 — RR-12 / RR-13 / RR-16 kapatma (tez + uygulama: Opus; antitez + inceleme: agy)

Gölge kip (`shellgate.effects`, would_block denetimi) yerine, P5'in ölçülmüş "düzeltme adayı" ailelerini kapatmak
seçildi: üçü de dar, ölçülebilir ve yanlış alarm yüzeyi küçük.

**Tez (Opus).** RR-13: `_unwrap` `env -C` dizinini kaydeder; komut bu dizinde YEREL bağlamla çözülür, kabuğun dizini
değişmez. RR-12: `-C`'siz `tar -x` ve `-d`'siz `unzip` bulunulan dizini hedef ekler. RR-16: `sh -c KOD ARG0 ARG1`
için `find -exec`'teki konumsal açma ortak yardımcıya taşınır.

**Antitez (agy, tasarım).** [YÜKSEK] stdout'a açma (`tar -xOf`, `--to-stdout`, `--to-command`) yanlış alarm olurdu;
[YÜKSEK] mevcut `tar` harf toplama ekli değerleri kip sanıyor (`-tf/a.tar.xz` → `x`); `cat a.tar | tar -x` gerçek
pozitiftir.

**İnceleme (agy, uygulama; 7 bulgu).** [YÜKSEK] `env -iC D` / `-iu X -C D` kümeleri atlatıyor; [YÜKSEK] konumsal desen
eşsiz bir `"` yutup satırın tırnak dengesini bozuyordu; [ORTA] `tar -xC D`, birden çok `-C`, `unzip -od D` hem
yanlış alarm hem atlatma; [ORTA] `unzip -Pcl`/`-x*.csv` değer harfleri kip sanılıyordu; [ORTA] `"$1/a.md"` boşluklu
değerde çift tırnak içinde `shlex.quote` (eski davranış da böyleydi); [DÜŞÜK] `tar -f -x.tar` ve `--to-command`
komutunun taranmaması; [DÜŞÜK] eksik testler.

**Sentez.** Hepsi kabul ve düzeltildi: `env` kısa kümeleri argüman alan harfte biter; konumsal açma tırnak durumunu
izleyen tarayıcı (tek tırnak dokunulmaz, çift tırnakta kaçırılmış değer, dışarıda `shlex.quote`); `_tar_scan`
(sıralı `-C`'ler, tüketilen değer sözcüğü atlanır, `--to-command` kabuk kodu olarak taranır) ve `_unzip_scan`
(liste/sına kipleri `-d` ile de yazmaz). Bir test beklentisi yanlıştı (`unzip -Pcl` gerçekten açar; `cl` parola).
RR-18'in `env -C` örneği de artık köprü kapısında yakalanıyor. Test: `tests/test_shellgate_rr.py` (18 → 24 test).

**Not (canlı sistem).** Bu turda Opus'un yama komutları iki kez canlı yükseltme kapısına (yetki listesi) takıldı:
komutlar yükseltilmiş yetki ÇALIŞTIRMIYORDU; yalnız heredoc gövdesinde (veri) o aracın adı geçiyordu. Kapı
atlatılmadı; düzenlemeler düzenleme aracıyla yapıldı. Yanlış alarm, sonraki tur için aday: heredoc gövdesi komut
değil veridir.

