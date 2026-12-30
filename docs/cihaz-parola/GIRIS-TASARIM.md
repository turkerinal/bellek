# Cihaz parolası girişi: CLI menüsü ve Telegram (tasarım)

Durum: uygulandı, 2026-12-30 (S-214, DP-14). Bu belge kararın gerekçesidir; güncel davranış `docs/device-passwords.tr.md` içindedir.

## 1. İstek ve sınırlar

- Kullanıcı uzun komut yazmadan menüden cihaz seçer, parolayı girer; bağlantı ve yetki sınanır; açık onayla kaydedilir.
- Telegram'da `/cihaz sifre` ile benzer akış.
- Parola ajana, LLM'e, sohbet geçmişine, günlüğe, veritabanına, kasaya (git) düz metin olarak girmez. Başarısızlıkta kayıt yoktur.
- Kayıt var olan yolla durur: Secret Service, KWallet ya da root deposu; içinde yalnız mühür. Yalnız allowlist'li root aracısı açar.

### "Root parolası" yerine sudo hesabı
Bugünkü aracı `sudo` parolasıyla çalışır, root ile girmez. Öneri böyle kalsın: root parolası her şeyi açar, `su` uçbirim ister ve cihazların
çoğunda root ile SSH kapalıdır. Cihazda yalnız bu iş için, ajanın SSH anahtarının bulunmadığı ayrı bir sudo hesabı kullanılır (DP-1).

### Ana cihaz menüde yer almaz
Ana cihazın kendi parolası saklanmaz: yerel root işleri `bellek yetki` listesiyle parolasız ve dar kapsamda yürüyor. Saklamak yeni yetenek
getirmez, yalnız sızabilecek bir sır ekler (S-48, S-210).

## 2. Tehdit modeli

| Saldırgan / kaza | Yapabildiği | Beklenen koruma |
|---|---|---|
| Aynı kullanıcı hesabındaki ajan | Yerel listeyi, botu, bot anahtarını, motoru, kasayı okur/yazar; root değildir | Düz parolayı hiçbir dosyada bulamaz; Telegram yolunda bot anahtarıyla iletiyi okuyabilir (DP-14) |
| Aynı ajan, girişten ÖNCE ortamı bozmuş | Sahte pencere ya da terminal gösterir, tuşları izler | Tam önlenemez (DP-3); hedef gösterilir, bozulma denetimi yapılır |
| Telegram sunucusu, ele geçmiş Telegram hesabı ya da bot anahtarı | Bot sohbetini okur | Yok: T0 seçildi, parola silinene dek (sunucuda belki sonra da) görülebilir (DP-14) |
| Kullanıcının öteki Telegram cihazları, bildirimler | Gönderilen iletiyi gösterir | Yalnız silme; silinmeden önce görülmüş olabilir (DP-14) |
| Hedef hesabı ele geçiren | Parolayı girdiden yakalar | DP-1: ayrı hesap |
| Yanlış parola | Hesap kilitlenir, bozuk kayıt kalır | Deneme sınırı, kayıttan önce sınama |

## 3. CLI menüsü (öneri: önce bu)

Terminalde tek komut: `bellek cihaz parola`. Masaüstü simgesi yapılmadı (kullanıcı kararı).

    Cihaz parolaları
      1) sunucu   kayıt yok
      2) laptop       kayıtlı, 2026-12-30
      0) çıkış
    Seçim:

    sunucu
      1) Parola ekle ya da yenile
      2) İptal et
      0) geri

Akış:
1. Hesabı kullanıcı yazar (yerel liste güvenilmezdir, S-212). SSH kimliği, izinli işlemler ve kapsam gösterilir. Menü üç hazır
   düzey sunar, varsayılanı dardır (`dene`, `gunluk-hata`); `parola-ekle` ise `--islem` verilmezse hepsini açar.
2. Parola echo kapalı iki kez sorulur (`getpass`; `_gizle()` ile döküm ve bellek okuma kapalı). TTY yoksa ya da süreç bir ajanın altındaysa
   komut çalışmaz (`_kendi_terminali`). Parola argüman, ortam değişkeni ya da dosya olarak hiç kabul edilmez.
3. **Sınama kayıttan öncedir.** Bugün `parola-ekle` önce kaydeder, sonra dener; hatada kayıt kalır. Yeni aracı isteği `sina`: mührü açar,
   sabit `dene` betiğini çalıştırır, `gecerli`ye yazmaz, eski kayda dokunmaz.
4. Sonuç gösterilir: bağlantı, SSH kimliği, parola, sudo yetkisi. Hepsi geçerse "1) Kaydet 2) Vazgeç". Yalnız 1 kaydeder;
   eski mühür o anda iptal edilir.
5. Hata, Vazgeç, Ctrl-C ya da süre aşımında kayıt yapılmaz, eski parola geçerli kalır.

Sınırlar:
- Yanlış parolada en çok 2 deneme, sonra o cihaz için 15 dakika bekleme. Sayaç root'taki aracıda durur; yerel dosyada dursa ajan sıfırlardı.
  Aksi halde `sina` ajana parola tahmin aracı olurdu. Sayaç `calistir`daki redleri de sayar.
- İlk kez eklenen hesapta aracının SSH anahtarı yoktur; anahtar önce var olan SSH anahtarlarıyla, olmazsa
  az önce yazılan parolayla eklenir. Anahtar eklenir ama kayıttan
  vazgeçilirse anahtarı kaldırma da önerilir: "kayıt yok" iletisi cihazda kalan anahtarı gizlememelidir.
- Aracı kurulu değilse menü bunu söyler. İlk kurulum bir kez bu bilgisayarın `sudo` parolasını ister; aynı pencerede sorulabilir, saklanmaz.

## 4. Telegram: düz parola iletisinin riski

İlk öneri bunu reddetmekti; kullanıcı riski kabul etti (§5 T0). Gizlilik garanti edilemez:
- Bot sohbeti uçtan uca şifreli değildir. Telegram bulut sohbetlerini sunucusunda tutar; bot okuyana kadar güncelleme 24 saate dek bekler.
- `deleteMessage` yalnız sonradan siler. İleti o ana dek öteki cihazlara ve bildirimlere ulaşmıştır; silme hata da verebilir (bot kapalı,
  ağ yok). Sunucudan gerçekten silindiği doğrulanamaz.
- Aynı kullanıcıdaki ajan bot anahtarını okuyabilir ve botla aynı güncellemeleri isteyebilir.
- Nöbet düzeninde iletinin tamamı öteki cihaza `bellek kutu` ile, yani özel kasa deposu üzerinden gider (`cihazlar.py` `guncelleme_ilet`):
  parola git geçmişine girerdi.
- Komut olmayan ileti asistana (LLM) gider. Süre dolduktan sonra gelen ya da yanlış zamanda yazılan parola oraya düşer.

Değerlendirilen kontroller:

| Kontrol | Çözdüğü | Çözmediği |
|---|---|---|
| İletiyi hemen silme | Ekranda kalması | Sunucu kopyası, bildirim, bot kapalıyken gelen ileti |
| Günlük, veritabanı, LLM'e sokmama | Yerel kopyalar | Yukarıdakiler; ajanın bot anahtarı |
| Tek kullanımlık 2 dakikalık süre | Eski isteğin kullanılması | İletinin içeriği; geç gelen parola |
| Deneme sınırı | Tahmin, hesap kilitlenmesi | Sızıntı |
| Kendi kendini silen ileti | — | Bulut sohbetinde metin iletisi için bot düzeyinde güvence değil |

Kontroller riski azaltır, garanti etmez.

## 5. Telegram: seçenekler

### T0 — Parola Telegram'a yazılır, bot okuyunca siler (KULLANICI KARARI, 2026-12-30)
Kullanıcı kolaylığı seçti: parolanın silinene dek Telegram'da görünebilmesi kabul edildi (S-214, DP-14).

1. `/cihaz sifre` → `1) sunucu  2) laptop` düğmeleri → hesap ve SSH kimliği gösterilir → bot "parolayı bu iletiye yanıt olarak yazın" der
   (`force_reply`).
2. **O iletiye verilen her yanıt paroladır**, süre dolmuş olsa da: asistana, öteki cihaza, kutuya (git) ve günlüğe gitmez. Akış açıkken yanıt
   olmadan yazılan metin de böyle işlenir. Süresi geçmiş yanıt kullanılmadan silinir.
3. Bot iletiyi okur okumaz siler, parolayı motora yalnız standart girdiden verir, diske yazmaz. Silinemezse "elle silin" der.
4. Bağlantı ve sudo sınanır; sonuç "Kaydet / Vazgeç" düğmeleriyle gösterilir. Karar beklerken bot düz parolayı bilerek
   tutmaz (Python belleğinden silindiği garanti edilemez, DP-14).
   Yalnız "Kaydet" kayıt yapar; 3 dakikada karar yoksa mühür atılır.
5. İstek tek kullanımlık, 3 dakika geçerli; yanlış parolada en çok 2 deneme, sonra 15 dakika bekleme (sayaç aracıda).

Motor parolayı bugün yalnız kullanıcının kendi terminalinden alır (`_terminal_ister`). T0 için ikinci bir giriş yolu gerekir: ajanın da
çağırabileceği bu yol yalnız parola ALIR, hiçbir parolayı göstermez. Ajan onunla sahte kayıt ekleyebilir; bu bugün de mümkündür (DP-11).

**Kabul edilen kalan risk:** Telegram sunucusu, kullanıcının öteki Telegram cihazları ve bildirimler parolayı silinmeden önce görebilir;
bot anahtarını okuyabilen yerel ajan da görebilir. "Ajan parolayı göremez" sözü bu yolda verilmez, belgede ve ilk kullanımda söylenir.
Azaltma: başka yerde kullanılmayan parolası olan ayrı bir sudo hesabı.

Aşağıdaki T1-T3 değerlendirildi, seçilmedi.

### T1 — Telegram başlatır, parola bilgisayarda yazılır
`/cihaz sifre` → cihaz düğmesi → işlem düğmesi (ekle/yenile, iptal) → ana cihaz ekranında §3 menüsü o cihaz seçili açılır → sonuç Telegram'a
yazılır (`kaydedildi`, `parola reddedildi`, `süre doldu`; ayrıntı ve parola yok).
- Telegram'dan yalnız cihazın adı ve işlem geçer. İstek tek kullanımlık, 3 dakika geçerli, aynı anda tek istek, saatte en çok 5.
- Sınırı: kullanıcı bilgisayarın başında olmalı. Uzaktayken yalnız iptal ve durum çalışır; iptal onay ister.
- Kullanıcı yalnız az önce kendisinin istediği pencereye yazmalıdır. Pencere istek kodunu gösterir, Telegram'daki kodla karşılaştırılır.
  Kod tesadüfi pencereyi ayırır; botu değiştirmiş bir ajana karşı koruma değildir (DP-3).

### T2 — Telefonda mühürleyen küçük sayfa (Mini App; isteğe bağlı ikinci aşama)
Düğme bir Telegram Mini App açar. Sayfa parolayı telefonda, aracının açık anahtarıyla mühürler; `sendData` ile yalnız mühür gelir
(sınır 4096 bayt). Mührü yalnız root aracısı açar. Uzaktayken de çalışır.
- Mühre cihaz adı, hesap, SSH kimliği, tek kullanımlık sayı ve son kullanma zamanı girer. Sayıyı aracı üretir ve bir kez kabul eder.
- Yalnız ilk kaydı §3 ile yapılmış cihazın **yenilemesi** için. Aracı hedefi ve SSH kimliğini root'taki kayıtla karşılaştırır; bunun için
  `gecerli` kaydına hedef ve SSH kimliği eklenmelidir (bugün yalnız mühür kimliği ve cihaz bağı var).
- Açık anahtarın parmak izi ilk kurulumda bilgisayar ekranıyla karşılaştırılır, telefonda saklanır; değişirse sayfa durur.
- **Kalan risk:** sayfa HTTPS ile yayımlanmalıdır. Sayfayı değiştirebilen (barındırma hesabına ya da push yetkisine erişen ajan dahil)
  parolayı düz metin alır. Bot anahtarına erişen de başka sayfa açtırabilir. Bu yüzden T2 ajana karşı T1'den zayıftır; Telegram
  sunucusuna karşı ise parolayı gizler. Sayfa ajanın yazamadığı ayrı bir hesapta durmadıkça önerilmez.

### T3 — Yalnız durum ve iptal
Telegram'da parola girişi hiç olmaz. En küçük yüzey.

### Bütün seçeneklerde zorunlu
- `/cihaz sifre` bütün yönlendirmelerden ÖNCE yakalanır. Bugün eşleşmiş cihaz yokken `/cihaz …` sıradan işleme düşebiliyor.
- `/cihaz sifre <metin>` parola içerebilir: asistana ve öteki cihaza iletilmez, günlüğe içeriği yazılmaz, silinir.
- Yalnız eşleşmiş sohbet ve sahibi. İki cihazlı düzende komutu nöbetteki cihaz karşılar ve kayıt onda saklanır; yedeğin iletilerinde adı yazar.

## 6. Bileşenler

| Yer | Değişiklik | Aracı değişir mi |
|---|---|---|
| `cihazaraci.py` | `sina` isteği, root'ta deneme sayacı | evet: yeni tam test ve denetim |
| `cihazparola.py`, `device_password.py` | sına → onayla → kaydet sırası, menü | hayır |
| bellek-extra `bot.py` | `/cihaz sifre` (T0): yakalama, silme, düğmeler | hayır |

Sıra: (1) aracı ve CLI menüsü, (2) Telegram T0. Her aşama: tam test, gizlilik taraması, bağımsız Opus 5.6 low denetimi.

## 7. Kabul sınamaları

- Yanlış parola, kopuk ağ, değişmiş SSH kimliği, "hayır", Ctrl-C: yeni kayıt yok, eski kayıt geçerli.
- TTY'siz ya da ajan altında: parola sorulmadan ret. Echo kapalı (pty ile sınanır).
- İşaretli sahte parola süreç listesinde, ortamda, günlükte, durum dosyasında, kasada (kutu dahil), LLM isteğinde ve botun gönderdiği iletilerde aranır: bulunmaz.
- `sina` sınırı: üçüncü yanlış denemede cihaza bağlanılmaz; yerel dosyaları silmek sayacı sıfırlamaz.
- Telegram: süresi geçmiş, yinelenen ve başka sohbetten gelen istek reddedilir; akış sırasındaki ve süre dolduktan sonraki
  yanıt asistana ulaşmaz; silme başarısızsa kullanıcıya söylenir.

## 8. Karar

Telegram: T0 (kullanıcı, 2026-12-30). Kod yazıldı; canlı kurulum ayrı onay ister.
