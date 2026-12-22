# Host ayrıntıları: Antigravity CLI ve OpenChamber

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

## Antigravity CLI (`agy`)

`bellek setup` vault'a `.agents/hooks.json` yazar: `cd ~/bellek-vault && agy` ek adım istemez. bellek yalnız kasa
klasöründe açılan CLI'de çalışır; genel (küresel) köprü 0.107.0'da kaldırıldı.
Kanca olayları (agy 1.5.14'te canlı doğrulandı, S-90): `SessionStart` kartı (kalıcı `systemMessage`), `PreInvocation`
(tur başına bir kez) ilgili kayıtlar + kullanıcı mesajı alıntı yakalama (`lastUserInput`), `PreToolUse` yazma kapısı
(`write_file`/`edit_file`/`write_to_file`/`replace_file_content`/… + `run_command` kabuk kapısı + MCP), `PostToolUse` düzenleme izi,
`Stop` görünüm yenileme + tur sonu commit + bir kez "kayıt yok" hatırlatması (`decision: continue`). agy'de `SessionEnd`
yoktur: hatırlatmaya rağmen kayıt yazılmazsa deterministik `episode` hatırlatmanın ardından gelen `Stop`'ta yazılır.
Sınırlar için `docs/DECISIONS.md` S-90.

## OpenChamber ile kullanım

OpenChamber, OpenCode sunucusunun arayüzüdür: vault klasörünü proje olarak açmak yeter, `.opencode/plugins/bellek.js`
kendiliğinden yüklenir. Hem OpenCode modelleri hem Claude Agent sağlayıcısı (Claude aboneliği) aynı eklentiden geçer.
2026-11-14 canlı testi (opencode 2.2.7, `claude-agent/haiku`): oturum kartı ve tur bağlamı modele ulaşır, önbellek
turlar arasında korunur, koruma kapısı kabuk ve yazma araçlarını engeller, "dosya değişti, kayıt yok" uyarısı sonraki
tura taşınır, 30 dakikalık boşta özeti yazılır. Sıcak tutma pingi kanca tetiklemez, boşta sayacını sıfırlamaz ve
oturumun önbellek önekini okur (6 oturumun 5'inde; birinde ping öneki tutturamadı, neden bulunamadı).

OpenChamber ya da OpenCode fark edilince (ayar dosyaları varsa) bellek önerilen ayarları kendisi kurar: çakışan üç
OpenChamber aracı kapalı, sıcak tutma "Seçilen oturumlar" 1 saat ve [docs/cache.tr.md](cache.tr.md)'deki sıkıştırma
değerleri (OpenChamber açıksa yerel ayar ucundan, kapalıysa dosyalardan `*.bellek-yedek-*` yedeğiyle; hata anında
fail-open). Bu `bellek setup`'ta, `bellek update`'ten sonra ve oturum başında (en sık 6 saatte bir) olur; sonradan
sizin değiştirdiğiniz değere dokunulmaz. Atlamak: `--no-openchamber` (kalıcı tercih olarak
`~/.config/bellek/openchamber.json` içine yazılır; güncelleme ve oturum başında da dikkate alınır) ya da
`BELLEK_OPENCHAMBER=0`. Bu ayar mantığı fiziksel olarak çıkarılabilen isteğe bağlı `bellek/ekler/openchamber/` alt
paketinde tutulur (`bellek/openchamber.py` ince uyumluluk adaptörüdür); ek yoksa çekirdek motor tek CLI ile eksiksiz
çalışır, otomatik adım sessizce atlanır, elle `./bellek openchamber` çağrısı açıklayıcı bilgi verir.
`./bellek openchamber --otomatik ac` veya `--otomatik kapat` cihaz tercihini değiştirir.
`openchamber-ayar` ek paketi etkinleştirme ve kontrol adımlarını içerir. Kod yalnız motorla birlikte gelir.
Vault kökünde `./bellek openchamber` ayarların, sıcak tutmanın ve küresel skill listesinin
durumunu ve önerileri gösterir, `./bellek openchamber --uygula` bütün önerileri (sizin değiştirdikleriniz dahil) uygular ve
Claude masaüstünün senkronladığı, aracı bu hostta olmayan skill'leri `opencode.json`'dan `skill.use deny` ile
yasaklar (skill dosyalarına dokunulmaz; tanımlar OpenCode'un her turuna yazıldığı için bağlam maliyetidir):

| OpenChamber Araçları | Öneri | Neden |
|---|---|---|
| Agent hafıza aracı (ve arka plan özetlemesi) | kapalı | bellek'in yanında ikinci bir hafıza açar |
| Proje bilgisi aracı | kapalı | notlar ve yapılacaklar OpenChamber'ın kendi deposuna gider; iş ve not kaydı bellek'tedir |
| Agent kontrol, zamanlama, Web, bildirim araçları | isteğe bağlı | bellek'le çakışmaz; her açık araç istem başına birkaç yüz token ekler |

## Ortak MCP ve skill'ler (`bellek ortak`)

Kasa kökünde `bellek ortak` eksikleri gösterir, `bellek ortak --uygula` eksik tanımları OpenCode, Claude Code, `agy`,
Codex ve yapılandırılmış Hermes profillerine ekler. Kaynakta kapalı sunucular kapalı eklenir (Claude'da yalnız o kasaya
aittir), mevcut ayarlar korunur, OAuth uç noktaları hesap bilgisi olmadan kapalı eklenir (ilgili CLI'da ayrı giriş
yapılır). Taşınabilir skill'ler yerel yasak kuralları değişmeden bağlanır. Dışlama listeleri
`~/.config/bellek/ortak.json` içindeki `haric_mcp` ve `haric_skill` alanlarındadır. Codex TOML için Python 3.11+ veya
`tomli`, mevcut Hermes YAML ayarları için `PyYAML` gerekir. Okunamayan dosyalara dokunulmaz ve bildirilir.
