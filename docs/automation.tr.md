# Otomasyon: gece denetimi, zamanlanmış görevler ve uzun işler

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

## Gece LLM denetimi (`bellek gece`)

`bellek setup` ile varsayılan olarak açılır (atlamak: `--no-gece`, yönetmek: `./bellek gece kur|durum|kaldir|bakim`):

- **Varsayılan olarak anahtarsız:** giriş yapılmış **OpenCode** veya **Claude Code** oturumunu otomatik algılar (ikisi
  de girişliyse `opencode → claude` yedek zinciri kurulur; `agy` kullanılmaz; zorlamak için
  `--cli opencode|claude [--model <model>]`). Özel OpenAI uyumlu uç nokta alternatif olarak sürer:
  `./bellek gece kur --base <URL> [--model <model>] --key-env <ENV>|--key-file <YOL>|--provider <hesap>`.
- **Yedek zincir ve özet modeli:** `--zincir "opencode:hesap1/model, opencode:hesap2/model, claude:sonnet"` kurulumda
  her halkayı sınar ve hata/zaman aşımı/geçersiz yanıtta sıradakine geçer.
  `./bellek gece ozet-model claude:claude-haiku-5-5` yalnız birleşik kart kuralları için ayrı, hızlı model atar (`-`
  sıfırlar).
- **Zamanlama, kapsam ve sınırlar:** `03:30`'da çalışır (Linux `systemd --user` + 12 saat sonra `bellek-bakim.timer`,
  Windows Görev Zamanlayıcısı kullanıcı oturumu açıkken, macOS launchd — yalnız birim testleriyle sınandı; kurulamazsa
  elle yönerge), ayarlar `~/.config/bellek/` altında `0600` izinle durur, kancalar susturulur (`BELLEK_KANCA=0`) ve gece
  başına varsayılan 20 CLI çağrısıyla sınırlıdır. Bayat dosya-kaynak alıntılarını (birebir kontrol + ikinci çağrı onayı)
  ve bayat `Durum (tarih):` pinned paragraflarını güvenle onarır. `--private` kayıtlar hiç gönderilmez; işlemler geri
  alınabilir (`restore`), hatalar sonraki oturum kartında ve `gece durum`'da görünür (`--tazele` şimdi ölçer;
  `./bellek gece bakim --kapat` 12 saatlik bakım zamanlayıcısını kaldırır).

## Zamanlanmış görevler (`bellek zamanla`)

Bir ajan istemini arayüz gerekmeden zamanında (Linux `systemd --user`, Windows Görev Zamanlayıcısı, macOS `launchd`)
kasada başsız çalıştırır ve sonucu episode olarak kaydeder. `--yaz` verilmezse salt okunurdur; ajan oturumundan `--yaz`
iş eklemek onayınızı ister. İş listesi cihazda durur (`~/.config/bellek/zamanla.json`), kasaya girmez.

```bash
./bellek zamanla ekle sabah-ozet --istem "Dünkü kayıtları ve açık görevleri özetle" --saat 08:30 --ajan claude
./bellek zamanla liste
./bellek zamanla calistir sabah-ozet
./bellek zamanla sil sabah-ozet
```

## Uzun işleri sürdürme (OpenCode 2)

Uzun bir işi normal bir cümleyle verin. Ajan `bellek_step` aracıyla hedefi, doğruladığı ilerlemeyi ve sıradaki adımı
yerel oturum durumunda saklayabilir; sıkıştırmada ve aynı sohbette "devam et" yazınca geri gelir, "dur" veya "iptal et"
temizler. Ajan son araç çağrısında devam isterse başarılı turun ardından aynı sohbet otomatik sürer — her kullanıcı
mesajı için en fazla **3 ek tur** (model kotası kullanır). Aynı ilerleme metni, kesinti, hata veya araya giren başka bir
araç devamı iptal eder; ajanın bunu istemesi ve hostun açık kalması gerekir. `BELLEK_STEP=0` aracı kapatır.

## Paralel worktree (`bellek devret --worktree`)

`./bellek devret --mode yaz --worktree --cwd PROJE --to claude,agy --pay "claude=uygulama" --pay "agy=testler" "ortak görev"`
ajanları `bellek projects dir` altındaki temiz, güvendiğiniz bir Git kökünde ayrı dal ve worktree'lerde çalıştırır
(`--mode yaz --devam dv-…` ile sürdürülür). İnceleme, birleştirme ve temizlik size aittir.

İlgili: [taze bağlamda değişiklik incelemesi](review.tr.md) ve [geliştirme modu](development-mode.tr.md).
