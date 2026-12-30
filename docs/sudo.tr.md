# Dar sudo yetkisi (`bellek yetki`)

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

Ajan bazı bakım işlerini (paket önbelleği, yetim paketler, kullanılmayan Flatpak runtime'ları) **şifre
sormadan ve şifre saklamadan** yapabilsin diye. Bu cihazın şifresi hiçbir yerde tutulmaz; sınır işletim sisteminin sudoers'ıdır:

```bash
bellek yetki durum                    # katalog, etkin eylemler, sudoers izni
bellek yetki kur [eylem …]            # etkinleştirir + ~/.config/bellek/yetki-kur.sh üretir (çalıştırmaz)
sudo sh ~/.config/bellek/yetki-kur.sh # SİZ, bir kez: visudo denetimi geçerse /etc/sudoers.d/bellek-yetki
bellek yetki calistir paket-onbellek --neden "…"  # ajan: sohbete yazılan onay kodu ya da Telegram onayı, sonra sudo -n; iz log/'a
bellek yetki calistir resmi-paket-kur clamav --neden "…"  # yalnız resmi + imzalı depodan paket kurar (S-50)
bellek yetki kaldir                   # kaldırma betiği üretir
```

sudoers yalnız katalogdaki **tam** komutları izinler (joker yok); ajan bunu genişletemez. Kanca sudo'ya şifre
beslemeyi (`-S`, `SUDO_ASKPASS`) her zaman, izin listesi dışı sudo'yu yetki etkinken reddeder. Her çalıştırma somut
bir gerekçe ister ve kullanıcı onayı sohbete kendisi yazdığı kodla, kendi terminalinde ya da Telegram'dan verir (eylem, komut, etki, geri alınabilirlik, gerekçe);
bu ayar root'a ait `/etc/bellek-yetki.json`'dadır, ajan kapatamaz. Gerekçe: DECISIONS S-48, S-49.

Öteki cihazlarınızın parolası isterseniz saklanabilir; ajan onu kullanır ama göremez: [device-passwords.tr.md](device-passwords.tr.md) (S-210).
