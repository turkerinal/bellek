# Taze bağlamlı kod incelemesi: `bellek devret --review`

> [README](../README.tr.md)'ye dön. English: the `.md` file with the same name.

Kendi değişikliğini inceleyen ajan kendi gerekçesini miras alır ve onaylamaya yatkındır. `bellek devret --review`
değişikliği başka bir ajana (ya da aynı CLI'nin yeni bir oturumuna) verir; o yalnız sınanan şeyi görür:

- **tanım**: `--spec <dosya>` ya da görev metni (ikisi verilirse birleşir);
- **diff**: `--diff <git aralığı>` (ör. `HEAD~1`, `main...HEAD`); varsayılan: proje klasörünün çalışma ağacı vs `HEAD`
  (izlenmeyen yeni dosyalar dahil); ağaç temizse ve bir daldaysan `main...HEAD` (ya da `master...HEAD`);
- **test sonuçları**: `--test "<komut>"` önce proje klasöründe çalışır, çıktının sonu (son 120 satır, en çok 6000
  karakter) çıkış koduyla isteme girer; ya da `--test-output <dosya>` kayıtlı çıktıyı kullanır. İkisi de yoksa
  inceleyiciye değişikliğin sınanmadığı söylenir.

Oturum geçmişi, yazarın gerekçesi ve hafıza kartı GİTMEZ: istem yalnız bu üç bloktan kurulur, inceleyici yeni bir
oturumda başlar (`--devam` reddedilir) ve alt süreç `BELLEK_SKIP=1` alır; bu, bellek'in hafıza enjeksiyonunu kapatır
(bellek kapısı ve tur sonu kurcalama denetimi açık kalır). Host CLI'nin kendi genel yönergeleri (ör.
`~/.claude/CLAUDE.md`) ve projenin kendi yönerge dosyaları yine yüklenir.

```
./bellek devret --review --to claude --model haiku -d ~/projeler/app --spec SPEC.md --test "python3 -m unittest -q"
./bellek devret --review --to opencode -d . --diff main...HEAD "/users'a sayfalama ekle; sayfa 50"
```

İnceleme her zaman salt okunurdur (`--mode oku` ayarları: Claude yalnız Read/Grep/Glob, OpenCode `bellek-oku` ajanı,
agy plan modu); `--mode yaz` reddedilir. İnceleyici değişikliği bağlamında görmek için proje dosyalarını okuyabilir.
Yanıt tanımın dilinde ve şu yapıdadır:

```
BLOCKING:
- ...
NON-BLOCKING:
- ...
TESTS MISSING:
- ...
VERDICT: PASS | FAIL
```

**Boyut tavanı.** İstem `inceleme_istem_chars` ile sınırlıdır (60000 karakter; komut satırı kısa olan Windows'ta
28000). Tanımın ve test çıktısının kendi tavanları vardır; kalan yer diff'indir. Sığmayan diff kesilir ve isteme
değişen dosyaları listeleyen, inceleyiciye onları doğrudan okumasını söyleyen bir not girer.

**Hafıza.** İnceleme her devir gibi kaydedilir: `episode` (etiketler `devir`, `inceleme`); hüküm, diff aralığı ve
değişen dosyalar, test kaynağı ve çıkış kodu, inceleyicinin çıktısı (`devir_output_chars` tavanıyla).
`--no-record` kaydı atlar.

**Çıkış kodu.** 0 yalnız `VERDICT: PASS`; 1 `FAIL`, çalışmayan inceleyici ya da hüküm satırı olmayan yanıt; 2 kullanım
hatası (incelenecek değişiklik yok, `--mode yaz`, `--devam`, `--test` ile `--test-output` birlikte, git deposu değil).

Sonucu inceleyicinin söylediği olarak aktar; bulgularına göre davranmadan önce onları doğrula. Zincirleme devir
koruması her `devret`teki gibi geçerlidir: devredilmiş bir oturum inceleme başlatamaz.
