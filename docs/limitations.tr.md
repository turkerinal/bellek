# Bilinen sınırlar

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

- **Her dil, her yazı:** kayıtlar kullanıcının dilinde yazılır ve aranır (İngilizce, Almanca, Rusça, Arapça, Hintçe,
  Bengalce, Tamilce, Tayca, Khmerce, Birmanca, Çince, Japonca, Korece ve Vietnamcada uçtan uca denendi). Hafif ek budama
  yalnız Türkçe içindir, öteki dillerde sözcüğün başka çekimi uzun ortak başından tanınır; boşluksuz yazılar karakter ikililerine bölünür. CLI'nin kendi iletileri şimdilik Türkçe.
- **Sözcüksel ve vektör arama:** salt sözcüksel arama (`--no-vektor` ya da çevrimdışı) eşanlamlı ve çapraz dil
  sorgularda zayıftır (holdout `paraphrase` 0,44). Yerel CPU vektör araması bu açığı büyük ölçüde kapatır, ancak boş
  dönmesi gereken sorgularda daha sık sonuç döndürür (kör v3: 10 vakadan 4'ü).
- **Yazma kapısı sınırı:** `PreToolUse` vault yollarında dosya araçlarını durdurur, ancak `bash` üzerinden keyfi yazmayı
  önleyemez (`doctor` yetim/geçersiz not olarak işaretler); gerçek sınır işletim sistemi izinleridir.
- **Kullanıcı alıntısı doğrulaması:** `authored_by=user` kancanın yakaladığı mesajlara dayanır; kanca yoksa yalnız
  etkileşimli terminal geçer.
- **Host doğrulaması:** Claude Code, OpenCode, Codex ve `agy` (1.5.14) gerçek host ve modelle canlı doğrulandı; Hermes
  yalnız host API sözleşmesiyle test edildi. Geliştirme modu Claude Code 2.1.330 ve OpenCode 2.3.2'de canlı, Codex ve
  `agy`'de sözleşme testiyle doğrulandı.
- **İşletim sistemleri:** Linux ve Windows 11 tüm test takımından ve uçtan uca gece zamanlamasından geçer (Windows'ta
  Claude Code kancaları Git Bash ister, vektör araması için `--vcredist` ile Visual C++ çalışma kitaplığı gerekir,
  `yetki` ve NTFS izin denetimi yoktur, gece görevi yalnız kullanıcı oturumu açıkken çalışır). macOS (`launchd`) yalnız
  birim testleriyle sınandı.
- **Web görevleri:** yalnız Linux. Sayfa modeli yine de yanıltabilir, yanıt yanlış olabilir. Modelin seçtiği arama sözcüğü
  ve bağlantı izinli siteye görünür. Düğmeler kurallarla sınıflanır; `form` vermeden önce o sitede neler yapılabildiğine
  bakın. claude CLI hesap e-postanızı modelin bağlamına kendisi koyar; bellek açık yazılmasını engeller, kodlanmış hâli
  geçebilir. Yerel sahte sitelerle sınandı, gerçek hesapla sınanmadı.
  Korunan kopya ve onay kaydı sıradan düzenlemeyi durdurur; kullanıcınızla zaten çalışan bir programı durdurmaz.
- **Geçici eşikler:** sayısal eşiklerin çoğu `PROVISIONAL`'dır ve gerçek kullanım vakalarıyla geliştirilmek üzere
  tasarlanmıştır.
