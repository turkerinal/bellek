# Mimari

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

```
vault/
├── notes/YYYY/MM/<tarih>-<slug>.md   authored, DEĞİŞMEZ (JSON frontmatter = geçerli YAML)
├── projects/<id>.md                  proje kimliği + yol takma adları
├── proposals/ (.expired/)            gece turu önerileri; süresi dolan taşınır, silinmez
├── skills/<ad>/SKILL.md              procedure+skill kaydından TÜRETİLİR (.rejected/ authored)
├── log/YYYY-MM-DD.jsonl              append-only denetim (her satırda policy_sha256)
├── log/counters.jsonl                sayaçlar (fail-open görünürlüğü)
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
