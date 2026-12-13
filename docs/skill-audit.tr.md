# Skill sapma denetimi (`bellek skill denetle`)

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

Bir skill'in gövdesi ajana talimattır, yanındaki betikler ajanın çalıştırdığı koddur. Skill sizin haberiniz olmadan
değişirse (bir senkron aracı, bir güncelleme, başka bir ajan, kurcalanmış bir indirme) ajan yeni metne uyar.
`bellek skill denetle` kurulu skill'lerinizin incelediğiniz andaki hâlini kaydeder, sonra neyin değiştiğini söyler.

```
bellek skill denetle --baseline   # yalnız terminal: bugünkü skill ağacını baseline olarak kabul et
bellek skill denetle              # salt okunur: baseline ile karşılaştır; sapmada çıkış 1
bellek skill denetle --json       # tam listeler (yeni / değişen / silinen skill ve dosyalar)
```

## Neye bakılır

bellek'in bildiği skill dizinlerinde her skill'in altındaki HER dosya (yalnız `SKILL.md` değil: betikler, gizli
dosyalar ve `__pycache__/*.pyc` de):

- vault içinde: `skills/`, `.claude/skills/`, `.agents/skills/`, `.opencode/skills/`, `.kiro/skills/`;
- OpenCode'un küresel kaynakları: `~/.claude/skills/`, `~/.agents/skills/`, `~/.config/opencode/skills/` ve
  `~/.config/opencode/opencode.json` `skills` listesindeki mutlak yollar;
- Gemini/agy kullanıcı skill'leri: `~/.gemini/skills/`, `~/.gemini/antigravity-cli/skills/`.

Skill, `SKILL.md` taşıyan bir dizindir (en çok altı katman derin; gizli dizinler ve `node_modules` atlanır — OpenCode'un
kuralı) ya da kaynağın kökündeki düz bir `*.md` dosyası. agy'nin kendi paketiyle gelen `builtin/skills` izlenmez:
her agy güncellemesi sapma görünürdü.

Baseline her dosya için sha256, boyut, mtime, kaynak (`claude`, `opencode`, `vault`, …) ve ait olduğu skill'i saklar;
sembolik bağlantının hedefi de saklanır. Yalnız içerik (ve bağlantı hedefi) sayılır: tek başına mtime değişimi sapma
değildir. Büyük ağaçlar 20 000 dosyada kesilir; tavan aşılırsa rapor `KISMİ` der.

## Rapor

`bellek skill denetle` yeni, değişen ve silinen **skill**'leri (beliren, değişen ya da kaybolan skill dizini) ve
**dosya**ları listeler. Çıkış kodu: `0` sapma yok ya da henüz baseline yok, `1` sapma var ya da baseline okunamıyor.
Baseline yoksa nasıl alınacağını yazar. Hiçbir şey yazmaz; ajanlar da çalıştırabilir.

`bellek doctor` baseline varsa aynı karşılaştırmayı yapar; sapmada ya da okunamayan baseline'da uyarı ekler
(`info.skill_denetle` sayıları taşır). Baseline yoksa sessiz geçer.

## Baseline ve neden korumalı

`--baseline` `.bellek/skill-baseline.json`'ı yazar. Yalnız etkileşimli terminalde çalışır: ajan oturumunda (ajan ortam
değişkenleri, TTY yok ya da ata süreçlerde bir ajan CLI'si) reddedilir ve `gate_blocked` (`skill_baseline_agent`) olarak
sayılır. Yoksa ajan bir skill kurup ya da değiştirip kendi değişikliğini "kabul" ettirebilirdi.

Dosya iki yoldan daha korunur:

- **Kapı:** `.bellek/skill-baseline.json` varsayılan korumalı listededir (`policy.json` koruma ekleyebilir,
  kaldıramaz). Onu yazan ya da silen ajan düzenlemesi ve kabuk komutu engellenir.
- **Git:** korumalı yapılandırmadır (`skill_baseline` sınıfı). `bellek skill denetle --baseline` yazdığında motor
  commit'ler; başka yoldan değişirse tur sonu commit'ine girmez ve `bellek doctor` HATA verir
  (`bellek commit --geri-al .bellek/skill-baseline.json` geri yükler).

Baseline makineye özgüdür: vault senkronlanır ama küresel skill'ler makineden makineye değişir. Her makine kendi
girdisini `makineler.<makine adı>` altına yazar; başka makinenin girdisi kullanılmaz.

## Sınırlar

- Değişikliği bulur, niyeti değil. Değişikliğin zararsız olup olmadığına siz karar verirsiniz; `--baseline` ile kabul
  edersiniz.
- Baseline alındığında zaten kötü olan skill onunla birlikte kabul edilir. Yeni skill'leri kabul etmeden önce okuyun.
- Yukarıdaki liste dışındaki skill dizinleri (vault dışı proje dizinleri, başka araçların özel dizinleri) izlenmez.
- Ajan oturumu dışında sizin adınıza komut çalıştırabilen bir saldırgan baseline'ı yeniden yazabilir; git geçmişi
  değişikliği yine gösterir.
