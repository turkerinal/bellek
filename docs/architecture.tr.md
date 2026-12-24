# Mimari

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

```
vault/
├── notes/YYYY/MM/<tarih>-<slug>.md   authored, DEĞİŞMEZ (JSON frontmatter = geçerli YAML)
├── projects/<id>.md                  proje kimliği + yol takma adları
├── proposals/ (.expired/)            gece turu önerileri; süresi dolan taşınır, silinmez
├── skills/<ad>/SKILL.md              procedure+skill kaydından TÜRETİLİR (.rejected/ authored)
├── log/YYYY-MM-DD.jsonl              append-only denetim (her satırda policy_sha256)
├── log/counters-YYYY-MM-DD.jsonl     sayaçlar (fail-open görünürlüğü); eski counters.jsonl yerinde kalır ve okunur
├── policy.json                       kapı politikası (korumalı yollar, dört eksen)
├── .index/index.db                   ATILABİLİR: `bellek index rebuild` aynı sonucu verir
└── .locks/write.lock                 tek yazar
```

| Modül | Sorumluluk | Yapmaz |
|---|---|---|
| `vault.py` | tek yazma yolu: doğrula, yankı/gizli/kaynak kontrolü, süpersede, atomik yaz, log | ağ, model, skor |
| `index.py` | türev indeks, geçerlilik hesabı, kaynak durumu | authored dosyaya yazmak |
| `recall.py` | aday → uzunluk-bağımsız kapı → relative-idf skor → boost → blok → bütçe | dosya yazmak |
| `inject.py` | oturum kartı (`.index/dikkat.json` + `proposals/*.md` üzerinden bekleyen dikkat satırı dahil; `prefs.json`'da `"dikkat": false` ile kapanır) + tur başı recall, bütçe ve muhasebe | host API'si bilmek |
| `kartozet.py` | yakın kullanıcı kurallarını birleştiren, doğrulanmış türetilmiş kart satırları (`.index/kart-ozet.json`); yine sığmayan kural ilk mesajla gelir | kayıt değiştirmek |
| `gate.py` | dört eksen, fail-closed, `policy_sha256` | dosya yazmak |
| `night.py` | deterministik öneri + kapılı uygulama + TTL; LLM denetiminde iki modelin ortak kararıyla geri alınabilir arşiv | çelişkiyi tek modelle ya da denetim kaydı bırakmadan çözmek |
| `skill.py` | skill doğrulayıcı, türetilmiş SKILL.md | korumalı yola yazmak |
| `doctor.py` | yetim, çelişki, indeks, kaynak çürümesi, sayaçlar | authored dosyayı onarmak |
| `backup.py` | manifestli yedek + kanarya restore | yedeği "var" saymak |
| `senkron.py` | çok cihaz: fetch → birleştir → indeks; otomatik push + debounce | not yazmak, karar vermek |
| `github.py` | GitHub kimliği, private depo kur/doğrula, klon (ağ YALNIZ burada) | onay istemek, politika yazmak |
| `githubkur.py` | `github kur` akışı: depo → gizlilik → ilk gönderim → otomatik onay | onay almak |
| `onay.py` | süresiz onay süreci (ayrık pencere), bekleyen istek durumu | kurulum kararı vermek |
| `hosts/` | kanca adaptörleri (çekirdek bunları import etmez) | iş mantığı |

Sıralama: aday kümesi ters terim indeksinden; `idf(t)=ln((N+1)/(df+1))+1`,
`r_idf=idf/idf_max`; kapı uzunluk-bağımsız (`Σr_idf ≥ g`, çok terimde `min_shared=2`, tek
terimde ayrıca `df/N ≤ 0,60`); sıralama `Σr_idf / ln(10+|V|)` × kaynak çarpanı; boost
eşikten **sonra**. Bütün sabitler `bellek/constants.py`'de veri olarak durur ve her biri bir
fixture bandına ya da `PROVISIONAL` işaretine bağlıdır.

Değişmezler, sapmalar ve gerekçeleri: [`DECISIONS.md`](DECISIONS.md).

## Bozulma yolları ve önlemler

Ajan hafızası iki yoldan bozulur: model ne yazacağını unutur (hafıza boş kalır) ya da her şeyi yazar (hafıza kendi
yankısıyla dolar). `bellek` ikisini de modele bırakmak yerine **makine kapısına** bağlar:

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
| Gizli bilgi hafızaya girer | API anahtarı / token desenleri reddedilir; `<private>…</private>` ayıklanır, kapanmamış `<private>` metnin sonuna dek | `secret_detected` |
| Sessiz arıza | Her fail-open bir sayaç; `bellek status` kırmızıya döner | statik `except` denetimi |
| "Yedek var" ama çalışmaz | `bellek canary`: boş dizine aç, hash doğrula, yeniden kur, spot kontrol; kendi kırmızısını üretir | `--self-test` |

## Klasörler ve motor geliştirme

```text
~/bellek-vault/                vault — ikinci beyin (ajan CLI'leri burada açılır)
├── notes/ pinned/ current/ …  hafıza
└── .bellek/motor/             çalışan motor (korumalı; kancalar çağırır)
~/bellek-projects/             varsayılan proje çalışma klasörü (vault dışında)
└── bellek/                    motorun geliştirme deposu (git) — düzenlenebilir
```

`~/bellek-projects/bellek/` içinde geliştirin, testleri koşun, ardından vault kökünde `./bellek update` çalıştırın
(`.bellek/motor/SOURCE`'tan okur; duman testi başarısızsa geri alır):

```bash
python3 -m unittest discover -s tests -t .         # tam stdlib test takımı
python3 scripts/fixture_run.py                     # donmuş fixture, bant kırılımı
python3 scripts/fixture_run.py --no-manifest --corpus tests/holdout/corpus.json --cases tests/holdout/cases.json
python3 scripts/holdout6.py
python3 scripts/perf_olcek.py --sizes 100 1000 --samples 8
python3 scripts/kurulum_sinama.py                  # temiz HOME uçtan uca kurulum sınaması (ağsız, adım adım PASS/FAIL)
```
