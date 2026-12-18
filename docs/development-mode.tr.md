# Geliştirme modu (S-96)

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

Ajan bir git deposunda (vault dışında) **ilk kez kod dosyası** düzenlediğinde kendiliğinden açılır; anahtar sözcük
tahmini yoktur, tetikleyici düzenlemenin kendisidir. Belge ve ayar dosyaları (`.md`, `.toml`…) açmaz.

- **Protokol, bir kez:** o tura kısa bir geliştirme protokolü girer (hata düzeltmede önce eski kodda kırmızı test;
  "çalışıyor" demeden önce testi o turda koş ve çıktısını göster; ara ajanın "başardım" raporu kanıt değil; adım
  sonrası commit). Depo kayıtlı bir projeyse ve oturum başka kapsamda açıldıysa (ör. OpenChamber oturumu vault'ta,
  düzenlenen proje başka klasörde) **o projenin dersleri ve tercihleri** de gelir; kartta görünmüyorlardı.
- **Test hatırlatması, bölüm başına bir kez:** kod son test komutundan sonra değiştiyse tur sonunda hatırlatır.
  Turu hiçbir zaman durdurmaz (S-161): Claude Code ve Codex'te kullanıcıya not olarak görünür; OpenCode'da not sonraki
  tura gider. Bir test komutu (`pytest`, `unittest`, `npm test`, `cargo test`, `go test`, `make check`… tam liste
  `bellek/gelistirme.py`) çalışınca bölüm kapanır; yeni bir kod düzenlemesi yeni bölüm açar. Test yoksa ajan bunu
  tek cümleyle söyler.
- Kapatmak: `prefs.json` içinde `"gelistirme": false` ya da ortamda `BELLEK_GELISTIRME=0`.
- Test komutu Claude Code'da oturum dökümünden (`transcript_path`) okunur: her `Bash` çağrısına kanca süreci
  eklenmez. OpenCode'da eklenti yalnız test kalıbına uyan kabuk komutunu kancaya yollar; eklenti sunucu açılışında yüklendiği
  için OpenCode'da mod, güncellemeden sonra sunucu yeniden başlatılınca devreye girer. agy ve ötekilerde test
  komutu kancaya gelmez; orada yalnız protokol çalışır (agy'de sonraki turun başında).

Fikir [obra/superpowers](https://github.com/obra/superpowers)'ın `verification-before-completion` ve TDD
becerilerinden uyarlandı; beceri yükleme zorunluluğu ve her oturuma giriş metni alınmadı.
