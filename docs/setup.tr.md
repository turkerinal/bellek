# `setup` neleri ayarlar

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

Ajanla kurulumun adımları [INSTALL.md](../INSTALL.md) dosyasındadır (İngilizce).

- **Sihirbaz ve bayraklar:** terminalde bayraksız `bellek setup` (ya da `--sihirbaz`) önce dilinizi sorar, işletim
  sistemini ve kurulu ajan CLI'lerini tanır, **Enter** ile varsayılanlarla kurar (`o` ile özelleştirilebilir). Etkileşimsiz
  koşularda (ajanlar/betikler) `--dil tr|en|<dil adı>` ve `--sorusuz` kullanılır.
- **Vault ve projeler düzeni:** `~/bellek-vault/` (hafıza + `.bellek/motor/` içinde gömülü motor) ve
  `~/bellek-projects/` (vault dışında kod/proje çalışma klasörü, `bellek projects dir`) klasörlerini kurar, ikisini
  `~/.config/bellek/config.json`'a yazar. Var olan kasalar (eski `~/bellek` kurulumları dahil) yerinde yeniden
  kullanılır. Başka konum: `bellek setup <klasör> [--projects <klasör>]` (ya da `--no-projects`). Vault'a koyduğunuz
  Obsidian notları aranır; `pinned/` altındaki dosyalar her oturumun kartına girer.
- **Yalnız kasa içi kancalar:** kancalar ve yerleşik skill'ler (`bellek`, `bellek-doktor`) vault içine yazılır
  (`.claude/`, `.agents/`, `.opencode/`, `.codex/`); kullanıcı genelindeki CLI ayarlarına bir şey eklenmez
  (0.107.0'dan beri). `bin/bellek` kurulumsuz çalışır; isterseniz `pip install .` (ya da `-e .`) ile `bellek` komutu
  `PATH`'e eklenir.
- **Varsayılan açık üç özellik (hepsi fail-open, ek bayrak gerekmez):**
  1. **Yerel CPU vektör araması** (diskte ~451 MB / 0,44 GB; atlamak: `--no-vektor`; ayrıntı:
     [docs/vector-search.tr.md](vector-search.tr.md)).
  2. **Anahtarsız gece LLM denetimi** (giriş yapılmış OpenCode veya Claude Code oturumunuzla; koşu başına en çok 100
     CLI çağrısı, bayat kayıt birikince 200; günde en çok iki koşu; atlamak: `--no-gece`; ayrıntı: [docs/automation.tr.md](automation.tr.md)).
  3. **Önerilen OpenChamber/OpenCode ayarları** (ikisi de yoksa dokunmaz; çakışan yerleşik hafıza/bilgi araçları kapalı,
     sıcak tutma ve sıkıştırma [docs/cache.tr.md](cache.tr.md)'deki gibi; yedekli; güncelleme ve oturum başında
     yeniden bakılır; sizin sonraki değişikliğiniz korunur; görmek/geri almak: `./bellek openchamber`, hepsini uygulamak:
     `./bellek openchamber --uygula`, atlamak: `--no-openchamber` ya da `BELLEK_OPENCHAMBER=0`).
- **Desteklenen hostlar:** Claude Code, OpenCode (`--host opencode`, 1.x ve 2.x), Antigravity CLI (`agy`,
  `.agents/hooks.json` `setup` ile yazılır), Codex (`--host codex`, `/hooks` ile tek seferlik güven onayı) ve Hermes
  (`--host hermes`). Eski `--vektor` ve `--gece` bayrakları uyumluluk için kabul edilir. Host ayrıntıları:
  [docs/hosts.tr.md](hosts.tr.md).
