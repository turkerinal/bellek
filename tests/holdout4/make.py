#!/usr/bin/env python3
"""Holdout v4 üreticisi (2026-12-02).

v3'ten bağımsız yeni bir kişi/konu dünyası. Sorgular doğal kullanıcı diline
yakın; paraphrase bandı bilerek başka sözcük ve başka kavramla yazıldı.
Bu dosya v4'ü üretir; eşik ayarı için kullanılmadı, koşumdan önce motor
davranışına göre sorgu değiştirilmedi.
"""
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
NOW = "2026-12-02T09:00:00Z"

PROJECTS = {
    "kavak-crm": "/holdout4/kavak-crm",
    "dere-mobil": "/holdout4/dere-mobil",
    "liman-analitik": "/holdout4/liman-analitik",
}

N = []


def n(key, kind, text, tags, **kw):
    d = {"key": key, "kind": kind, "text": text, "tags": tags}
    d.update(kw)
    N.append(d)


# --- global: kişi, ev, aile ------------------------------------------------
n("sehir-datca", "fact", "Datça'da, limana bakan taş bir evde yaşıyor.", ["şehir", "datça", "liman", "yaşam"])
n("ev-bahce", "fact", "Bahçesinde iki zeytin ağacı ve bir nar ağacı var, yazın damla sulama kullanıyor.", ["bahçe", "zeytin", "nar", "sulama"])
n("es-mert", "fact", "Eşi Mert su altı fotoğrafçısı ve dalış okulunda eğitmenlik yapıyor.", ["eş", "mert", "fotoğraf", "dalış"])
n("oglu-aras", "fact", "Oğlu Aras on iki yaşında ve hafta sonları kano antrenmanına gidiyor.", ["oğul", "aras", "kano", "çocuk"])
n("kopek-findik", "fact", "Golden retriever cinsi köpeği Fındık altı yaşında ve eklem ilacı kullanıyor.", ["köpek", "fındık", "evcil-hayvan", "ilaç"])
n("anne-trabzon", "fact", "Annesi Trabzon'da yaşıyor, her ayın ilk pazarı onu görmeye gidiyor.", ["anne", "trabzon", "aile", "ziyaret"])
n("kardes-cem", "fact", "Kardeşi Cem İzmir'de gemi acentesinde çalışıyor.", ["kardeş", "cem", "izmir", "iş"])
n("dogum-bilgi", "fact", "12 Ağustos 1985 doğumlu ve kan grubu 0 Rh negatif.", ["doğum", "kan-grubu", "kimlik", "sağlık"])
n("astim-ilac", "fact", "Astımı için sabah akşam iki doz budesonid sprey kullanıyor.", ["astım", "ilaç", "sprey", "sağlık"])
n("toz-alerjisi", "fact", "Ev tozu alerjisi var, yatak odasında HEPA filtreli süpürge kullanıyor.", ["alerji", "toz", "süpürge", "sağlık"])
n("goz-numarasi", "fact", "Gözlerinde 1.75 numara hipermetrop var, okurken gözlük takıyor.", ["göz", "gözlük", "hipermetrop", "sağlık"])

# --- global: ulaşım, para, tatil -------------------------------------------
n("araba-clio", "fact", "2019 model benzinli Renault Clio'su var, şehir içinde 6 litre yakıyor.", ["araba", "renault", "clio", "yakıt"])
n("kasko-allianz", "fact", "Arabanın kaskosu Allianz'da ve poliçe her yıl ocakta yenileniyor.", ["kasko", "sigorta", "poliçe", "araba"])
n("bisiklet-is", "preference", "Hava yağışlı değilse işe katlanır bisikletle gidiyor.", ["bisiklet", "ulaşım", "iş", "spor"])
n("konut-kredisi", "fact", "Ev kredisi 2031'de sona eriyor, aylık 9.800 lira ödüyor.", ["kredi", "konut", "borç", "finans"])
n("birikim-fon", "fact", "Birikimini serbest fon sepetinde tutuyor ve ayda bir gözden geçiriyor.", ["birikim", "fon", "yatırım", "finans"])
n("fatura-otomatik", "preference", "Elektrik, su ve internet faturalarını otomatik ödemeye bağlamış.", ["fatura", "otomatik-ödeme", "elektrik", "internet"])
n("banka-is", "fact", "Maaş hesabı İş Bankası'nda, kredi kartını yalnızca seyahatte kullanıyor.", ["banka", "iş-bankası", "kredi-kartı", "hesap"])
n("tatil-bozcaada", "fact", "Eylül tatili için Bozcaada'da bağ evi kiraladı.", ["tatil", "bozcaada", "bağ-evi", "eylül"])
n("yurtdisi-portekiz", "fact", "Kasımda Portekiz'e gitmeyi planlıyor, pasaportu 2029'a kadar geçerli.", ["seyahat", "portekiz", "pasaport", "plan"])

# --- global: hobiler, sağlık, düzen ---------------------------------------
n("kitap-bilimkurgu", "preference", "Bilimkurgu seviyor, son olarak Liu Cixin'in Üç Cisim Problemi'ni okudu.", ["kitap", "bilimkurgu", "okuma", "liu-cixin"])
n("muzik-caz", "preference", "Çalışırken caz dinliyor, en çok Bill Evans'ın Waltz for Debby albümünü açıyor.", ["müzik", "caz", "bill-evans", "çalışma"])
n("seramik-kursu", "fact", "Perşembe akşamları halk eğitim merkezinde seramik kursuna gidiyor.", ["seramik", "kurs", "hobi", "perşembe"])
n("fotograf-analog", "fact", "Pentax K1000 ile siyah beyaz film çekiyor, banyoyu kendi yapıyor.", ["fotoğraf", "pentax", "film", "hobi"])
n("kurek-spor", "fact", "Salı ve cuma sabahları kürek kulübünde tek çekiyor.", ["kürek", "kulüp", "spor", "sabah"])
n("uyku-duzeni", "preference", "22.30'dan sonra telefonu salonda bırakıyor, yatak odasına götürmüyor.", ["uyku", "telefon", "ekran", "alışkanlık"])
n("cay-tercihi", "preference", "Çayı demli ve iki şekerli içiyor, günde dört bardağı geçmiyor.", ["çay", "şeker", "içecek", "alışkanlık"])
n("memleket-rize", "fact", "Ailesi Rize'nin Çamlıhemşin ilçesinden, yaylaya her yaz çıkıyorlar.", ["memleket", "rize", "yayla", "aile"])
n("dis-kontrol", "fact", "Diş kontrolüne yılda iki kez gidiyor, en son ekimde gitti.", ["diş", "doktor", "kontrol", "sağlık"])
n("not-logseq", "preference", "Notlarını Logseq'te tutuyor, günlük sayfaları ayrı bir grafikte.", ["not", "logseq", "günlük", "düzen"])
n("plan-takvim", "preference", "Haftalık planını pazar akşamı dijital takvime işliyor.", ["plan", "takvim", "haftalık", "düzen"])
n("adim-sayisi", "fact", "Günde ortalama on bin adım atıyor, saati adımları sayıyor.", ["adım", "yürüyüş", "saat", "sağlık"])

# --- global: ev teknolojisi ------------------------------------------------
n("kombi-bosch", "fact", "Kombisi Bosch marka ve yıllık bakımı her kasımda yapılıyor.", ["kombi", "bosch", "bakım", "ev"])
n("kahve-cekirdek", "fact", "Kahve çekirdeğini iki ayda bir Kafein Kültür'den sipariş ediyor.", ["kahve", "çekirdek", "sipariş", "kafein-kültür"])
n("ev-sunucu", "fact", "Intel N100 mini bilgisayarda Jellyfin ve Immich çalıştırıyor.", ["sunucu", "jellyfin", "immich", "mini-pc"])
n("nas-qnap", "fact", "QNAP TS-464 NAS'ta film ve fotoğraf arşivini tutuyor.", ["nas", "qnap", "arşiv", "yedek"])
n("vpn-wireguard", "preference", "Ev ağına dışarıdan WireGuard ile bağlanıyor.", ["vpn", "wireguard", "ağ", "uzaktan-erişim"])
n("sifre-bitwarden", "preference", "Bütün parolalarını Bitwarden'da tutuyor, iki adımlı doğrulama açık.", ["şifre", "bitwarden", "güvenlik", "parola"])
n("mail-fastmail", "preference", "Kişisel e-postasını Fastmail üzerinden kullanıyor.", ["mail", "fastmail", "e-posta", "gizlilik"])
n("laptop-macbook", "fact", "İş bilgisayarı 16 GB RAM'li MacBook Air ve üzerinde macOS Sonoma var.", ["laptop", "macbook", "macos", "iş"])
n("masaustu-ubuntu", "fact", "Evdeki masaüstünde Ubuntu 24.04 ve GNOME kullanıyor.", ["masaüstü", "ubuntu", "gnome", "linux"])
n("monitor-lg", "fact", "Masasında 32 inç 4K LG monitör var.", ["monitör", "lg", "4k", "masa"])
n("klavye-hhkb", "fact", "Bilek ağrısı için HHKB Professional klavye ve trackball kullanıyor.", ["klavye", "hhkb", "trackball", "ergonomi"])
n("internet-superonline", "fact", "Evinde Superonline'ın 500 Mbps fiber hattı var.", ["internet", "superonline", "fiber", "bağlantı"])
n("bagis-wwf", "fact", "WWF Türkiye'ye her ay düzenli bağış yapıyor.", ["bağış", "wwf", "vakıf", "destek"])

# --- global: kararlar, prosedürler, dersler, görevler ----------------------
n("dil-karari", "decision", "Yeni kişisel projelerde TypeScript yerine Rust kullanmaya karar verdi.", ["rust", "typescript", "karar", "dil"])
n("konteyner-tercihi", "preference", "Ev sunucusunda sanal makineler yerine LXC konteynerleri tercih ediyor.", ["lxc", "konteyner", "sunucu", "sanal-makine"])
n("yedek-borg", "decision", "Yedekleri Borg ile şifrelemeye karar verdi, anahtar Bitwarden'da.", ["yedek", "borg", "şifreleme", "güvenlik"])
n("yedek-prosedur", "procedure", "Her cumartesi QNAP'taki arşivi harici diske eşleyip altı aylık arşiv tutuyor.", ["yedek", "prosedür", "qnap", "arşiv"])
n("araba-yag", "procedure", "Clio'nun yağını her 15 bin kilometrede yetkili serviste değiştirtiyor.", ["araba", "yağ", "bakım", "servis"])
n("ders-yedek-dogrulama", "lesson", "Geri yüklemesi denenmeyen yedek, felaket anında eksik çıktı.", ["yedek", "geri-yükleme", "ders", "felaket"], pattern="Yedeğin alındığını görmekle yetinip geri yüklemeyi hiç denememek", why_wrong="Disk arızasında arşivin bir kısmının yıllardır boş olduğu ortaya çıktı.")
n("ders-ssh-port", "lesson", "SSH portunu değiştirip güvenlik duvarı kuralını güncellememek sunucuya erişimi kesti.", ["ssh", "port", "güvenlik-duvarı", "ders"], pattern="SSH portunu değiştirirken güvenlik duvarında eski porta izin bırakmak", why_wrong="Yeni port dışarıdan kapalıydı, sunucuya ancak konsoldan girilebildi.")
n("ders-abonelik", "lesson", "Yıllık yenilenen aboneliği takvime yazmamak, kullanılmayan hizmete iki yıl para ödetti.", ["abonelik", "takvim", "bütçe", "ders"], pattern="Yıllık ödemeli hizmetleri otomatik yenileme tarihiyle takvime eklememek", why_wrong="İki yıl boyunca hiç açılmayan bir yazılıma tam ücret ödendi.")
n("ders-git-lfs", "lesson", "Büyük medya dosyalarını Git LFS kullanmadan depoya eklemek klonu şişirdi.", ["git", "lfs", "medya", "ders"], pattern="Videoları doğrudan Git geçmişine commit etmek", why_wrong="Depo birkaç gigabayta çıktı, yeni klonlar dakikalarca sürdü.")
n("ders-parola-tekrar", "lesson", "Aynı parolayı iki sitede kullanmak, bir sızıntıda diğer hesabı da riske attı.", ["parola", "sızıntı", "güvenlik", "ders"], pattern="Farklı hizmetlerde aynı parolayı tekrar etmek", why_wrong="Bir sitedeki sızıntıdan gelen parola ile e-posta hesabına giriş denendi.")
n("gorev-kasko-yenile", "task", "Ocakta biten kasko poliçesini yenilemek için acenteyi ara.", ["kasko", "sigorta", "yenileme", "görev"], state="open", due="2027-01-05")
n("gorev-fide-dikimi", "task", "Bahçeye iki fidan daha dik ve damla sulama hattını uzat.", ["bahçe", "fidan", "sulama", "görev"], state="open", due="2026-12-14")
n("gorev-pasaport", "task", "Portekiz yolculuğu öncesi pasaporttaki boş sayfaları kontrol et.", ["pasaport", "portekiz", "seyahat", "görev"], state="open", due="2026-12-20")
n("gorev-bozcaada-ulasim", "task", "Bozcaada feribotu için araç yerini ayırt ve dönüş saatini kesinleştir.", ["bozcaada", "feribot", "tatil", "görev"], state="open", due="2026-12-10")
n("gorev-dis-randevu", "task", "Diş hekiminden yılın ikinci kontrolü için randevu al.", ["diş", "randevu", "kontrol", "görev"], state="open", due="2026-12-08")
n("gorev-kombi-filtre", "task", "Kasım bakımında kombinin filtrelerini temizlet ve servis fişini sakla.", ["kombi", "bakım", "filtre", "görev"], state="done", due="2026-11-15")
n("gorev-kurek-lisans", "task", "Kürek kulübünün yeni dönem lisans formunu doldur.", ["kürek", "lisans", "kulüp", "görev"], state="done", due="2026-11-01")
n("gorev-vergi", "task", "Kira geliri için yıllık beyanname taslağını mali müşavire gönder.", ["vergi", "beyanname", "kira", "görev"], state="open", due="2027-03-01")
n("gorev-logseq-tasima", "task", "Logseq grafiğindeki eski günlük sayfaları arşiv sayfasına taşı.", ["logseq", "arşiv", "not", "görev"], state="done", due="2026-11-22")

# --- süpersede çiftleri ----------------------------------------------------
def pair(key, entity, attribute, old_text, new_text, tags_old, tags_new):
    n(f"{key}-eski", "fact", old_text, tags_old + ["eski"], entity=entity, attribute=attribute)
    n(f"{key}-yeni", "fact", new_text, tags_new + ["yeni"], entity=entity, attribute=attribute)


pair("editor", "metin-editoru", "varsayilan",
     "Uzun yıllar metin düzenleyici olarak Emacs kullandı.", "Artık metin düzenleyici olarak Neovim kullanıyor.",
     ["editör", "emacs"], ["editör", "neovim"])
pair("kabuk", "kabuk", "varsayilan",
     "Yıllarca kabuk olarak zsh kullandı, takma adları ona göre yazmıştı.", "Artık kabuk olarak nushell kullanıyor, tablo çıktısını seviyor.",
     ["kabuk", "zsh"], ["kabuk", "nushell"])
pair("font", "terminal-yazi-tipi", "varsayilan",
     "Terminalde Fira Code yazı tipini kullanıyordu.", "Terminalde artık Iosevka yazı tipini kullanıyor, gözü daha az yoruyor.",
     ["font", "fira-code"], ["font", "iosevka"])
pair("icecek", "sabah-icecegi", "tercih",
     "Sabahları sade Türk kahvesi içiyordu.", "Sabahları artık matcha latte içiyor, kafeini daha dengeli buluyor.",
     ["kahve", "türk-kahvesi"], ["matcha", "latte"])
pair("telefon", "telefon", "model",
     "Bir dönem Samsung Galaxy S21 kullandı, bataryası günü zor çıkarıyordu.", "Telefonu artık Nothing Phone 2 ve arayüzünü sade buluyor.",
     ["telefon", "samsung"], ["telefon", "nothing"])
pair("izleme", "izleme", "arac",
     "Sunucuları uzun süre New Relic ile izledi, maliyeti her ay artıyordu.", "Sunucu izlemesini artık Prometheus ve Grafana ile yapıyor.",
     ["izleme", "new-relic"], ["izleme", "prometheus"])

# --- proje: kavak-crm ------------------------------------------------------
n("kavak-port", "fact", "kavak-crm geliştirme ortamında 8090 portunu dinliyor.", ["port", "8090", "kavak-crm"], scope="kavak-crm")
n("kavak-db", "fact", "kavak-crm veritabanı PostgreSQL 16 ve yedeği her gece alınıyor.", ["postgresql", "veritabanı", "yedek", "kavak-crm"], scope="kavak-crm")
n("kavak-log", "fact", "kavak-crm loglarını Loki'ye gönderiyor ve Grafana'dan okunuyor.", ["log", "loki", "grafana", "kavak-crm"], scope="kavak-crm")
n("kavak-test", "fact", "kavak-crm testleri go test ve testify ile koşuluyor, rapor CI'a yükleniyor.", ["test", "go-test", "testify", "kavak-crm"], scope="kavak-crm")
n("kavak-redis", "fact", "kavak-crm oturum verisini Redis 7'de tutuyor, kayıtların ömrü yirmi dakika.", ["redis", "oturum", "önbellek", "kavak-crm"], scope="kavak-crm")
n("kavak-auth", "decision", "kavak-crm'de kimlik doğrulama için JWT yerine kısa ömürlü oturum çerezleri kullanılacak.", ["jwt", "oturum", "kimlik-doğrulama", "kavak-crm"], scope="kavak-crm")
n("kavak-hata", "preference", "kavak-crm'de hataları fmt.Errorf ile %w kullanarak sarmalamayı tercih ediyor.", ["go", "hata-yönetimi", "fmt", "kavak-crm"], scope="kavak-crm")
n("kavak-ders", "lesson", "kavak-crm'de önbelleği kayıt güncellenince temizlememek eski müşteri adlarını gösterdi.", ["önbellek", "redis", "tutarlılık", "kavak-crm"], scope="kavak-crm", pattern="Yazma yolunda önbelleği geçersiz kılmayı atlamak", why_wrong="Güncellenen kayıt ekranda dakikalarca eski haliyle göründü.")
n("kavak-deploy-eski", "fact", "kavak-crm uzun süre Heroku üzerinde çalıştı, kurulumu kolaydı.", ["deploy", "heroku", "kavak-crm", "eski"], scope="kavak-crm", entity="kavak-crm", attribute="deploy-hedefi")
n("kavak-deploy-yeni", "fact", "kavak-crm artık Scaleway'deki sunucuya deploy ediliyor, maliyeti yarıya indi.", ["deploy", "scaleway", "kavak-crm", "yeni"], scope="kavak-crm", entity="kavak-crm", attribute="deploy-hedefi")

# --- proje: dere-mobil -----------------------------------------------------
n("dere-port", "fact", "dere-mobil yerelde 19000 portunda Metro ile çalışıyor.", ["port", "19000", "metro", "dere-mobil"], scope="dere-mobil")
n("dere-deploy", "fact", "dere-mobil EAS Build ile derlenip mağazalara gönderiliyor.", ["deploy", "eas", "mobil", "dere-mobil"], scope="dere-mobil")
n("dere-e2e", "fact", "dere-mobil'de uçtan uca testler Maestro ile yazılıyor.", ["test", "maestro", "e2e", "dere-mobil"], scope="dere-mobil")
n("dere-state", "fact", "dere-mobil'de istemci durumu Redux Toolkit ile yönetiliyor.", ["redux", "state", "react", "dere-mobil"], scope="dere-mobil")
n("dere-stil", "fact", "dere-mobil'in arayüzü NativeWind ile yazılıyor, renkler tek dosyada.", ["nativewind", "tailwind", "tasarım", "dere-mobil"], scope="dere-mobil")
n("dere-i18n", "fact", "dere-mobil'de çeviri için i18next kullanılıyor ve Türkçe ile İngilizce destekleniyor.", ["i18n", "i18next", "çeviri", "dere-mobil"], scope="dere-mobil")
n("dere-hata", "fact", "dere-mobil'de istemci hataları Bugsnag'e raporlanıyor, kaynak haritaları otomatik yükleniyor.", ["bugsnag", "hata", "izleme", "dere-mobil"], scope="dere-mobil")
n("dere-router", "decision", "dere-mobil'de sayfa yönlendirmesi için Expo Router kullanılmasına karar verildi.", ["expo-router", "nextjs", "karar", "dere-mobil"], scope="dere-mobil")
n("dere-paket-eski", "fact", "dere-mobil'de paket yöneticisi olarak yarn kullanılıyordu, kurulumlar yavaştı.", ["yarn", "paket", "dere-mobil", "eski"], scope="dere-mobil", entity="dere-mobil", attribute="paket-yoneticisi")
n("dere-paket-yeni", "fact", "dere-mobil'de artık paket yöneticisi bun, kilit dosyası da ona göre tutuluyor.", ["bun", "paket", "dere-mobil", "yeni"], scope="dere-mobil", entity="dere-mobil", attribute="paket-yoneticisi")

# --- proje: liman-analitik -------------------------------------------------
n("liman-dagster", "fact", "liman-analitik'te zamanlanmış işler Dagster 1.9 üzerinde çalışıyor.", ["dagster", "zamanlama", "etl", "liman-analitik"], scope="liman-analitik")
n("liman-ambar", "fact", "liman-analitik'in veri ambarı DuckDB ve günlük yaklaşık 12 milyon satır yükleniyor.", ["duckdb", "veri-ambarı", "etl", "liman-analitik"], scope="liman-analitik")
n("liman-deploy", "fact", "liman-analitik AWS ECS Fargate'e deploy ediliyor, imajlar ECR'den çekiliyor.", ["aws", "ecs", "fargate", "liman-analitik"], scope="liman-analitik")
n("liman-log", "fact", "liman-analitik iş loglarını CloudWatch'a yazıyor ve otuz gün sonra siliyor.", ["log", "cloudwatch", "arşiv", "liman-analitik"], scope="liman-analitik")
n("liman-test", "fact", "liman-analitik'te testler pytest ile koşuluyor ve kapsam eşiği yüzde seksende tutuluyor.", ["pytest", "test", "python", "liman-analitik"], scope="liman-analitik")
n("liman-sir", "fact", "liman-analitik'in sırları AWS Secrets Manager'dan okunuyor, kod içinde anahtar tutulmuyor.", ["secrets-manager", "sır", "güvenlik", "liman-analitik"], scope="liman-analitik")
n("liman-metrik-port", "fact", "liman-analitik metriklerini 9200 portundan Prometheus'a açıyor.", ["metrik", "9200", "prometheus", "liman-analitik"], scope="liman-analitik")
n("liman-python-karari", "decision", "liman-analitik'te Python sürümü 3.13 olarak sabitlendi, bağımlılıklar uv ile kilitleniyor.", ["python", "uv", "sürüm", "liman-analitik"], scope="liman-analitik")
n("liman-ders", "lesson", "liman-analitik'te bellek limiti konmayan bir görev, düğümdeki diğer işleri açlığa düşürdü.", ["bellek", "limit", "oom", "liman-analitik"], scope="liman-analitik", pattern="Konteynere bellek limiti koymadan büyük dosya işlemek", why_wrong="Görev belleği şişirdi ve aynı düğümdeki diğer işler öldürüldü.")
n("liman-semaya-gorev", "task", "liman-analitik'te DuckDB şema göçünü tamamlayıp eski tabloları arşivle.", ["duckdb", "göç", "şema", "liman-analitik"], scope="liman-analitik", state="open", due="2026-12-12")

CORPUS = {
    "version": 1,
    "now": NOW,
    "projects": PROJECTS,
    "filler": {"count": 0, "seed": 1, "words_per_note": 1, "vocab": "x"},
    "common_suffix": "",
    "sources": {},
    "notes": N,
}

CASES = []


def c(cid, band, query, expected, **kw):
    d = {"id": cid, "band": band, "query": query, "expected": expected}
    d.update(kw)
    CASES.append(d)


# keyword
c("d001", "keyword", "Kafein Kültür", ["kahve-cekirdek"])
c("d002", "keyword", "Pentax K1000", ["fotograf-analog"])
c("d003", "keyword", "Bozcaada", ["tatil-bozcaada"])
c("d004", "keyword", "budesonid", ["astim-ilac"])
c("d005", "keyword", "HHKB", ["klavye-hhkb"])
c("d006", "keyword", "Logseq", ["not-logseq"])
c("d007", "keyword", "Allianz", ["kasko-allianz"])
c("d008", "keyword", "QNAP", ["nas-qnap"])

# inflection
c("d009", "inflection", "zeytin ağaçlarının sulanması", ["ev-bahce"])
c("d010", "inflection", "Aras'ın kano antrenmanı", ["oglu-aras"])
c("d011", "inflection", "kredinin son taksiti", ["konut-kredisi"])
c("d012", "inflection", "okuduğu bilimkurgu romanı", ["kitap-bilimkurgu"])
c("d013", "inflection", "kürek kulübündeki sabah antrenmanları", ["kurek-spor"])
c("d014", "inflection", "diş kontrollerinin sıklığı", ["dis-kontrol"])
c("d015", "inflection", "günlük attığı adımlar", ["adim-sayisi"])
c("d016", "inflection", "annesini ziyaret ettiği pazar", ["anne-trabzon"])
c("d017", "inflection", "kasko poliçesinin yenilendiği ay", ["kasko-allianz"])
c("d018", "inflection", "seramik kursunun günü", ["seramik-kursu"])

# diacritic
c("d019", "diacritic", "datca liman tas ev", ["sehir-datca"])
c("d020", "diacritic", "KOPEK FINDIK EKLEM ILACI", ["kopek-findik"])
c("d021", "diacritic", "cay demli sekerli", ["cay-tercihi"])
c("d022", "diacritic", "gozluk hipermetrop", ["goz-numarasi"])
c("d023", "diacritic", "BOZCAADA BAG EVI", ["tatil-bozcaada"])
c("d024", "diacritic", "kurek kulubu", ["kurek-spor"])
c("d025", "diacritic", "TUM PAROLALARIM", ["sifre-bitwarden"])
c("d026", "diacritic", "CAMLIHEMSIN YAYLA", ["memleket-rize"])

# english term
c("d027", "english_term", "Jellyfin", ["ev-sunucu"])
c("d028", "english_term", "WireGuard", ["vpn-wireguard"])
c("d029", "english_term", "Fastmail", ["mail-fastmail"])
c("d030", "english_term", "MacBook Air", ["laptop-macbook"])
c("d031", "english_term", "Nothing Phone 2", ["telefon-yeni"])
c("d032", "english_term", "Prometheus", ["izleme-yeni"])
c("d033", "english_term", "Borg", ["yedek-borg"])
c("d034", "english_term", "LXC", ["konteyner-tercihi"])

# phrase
c("d035", "phrase", "limana bakan taş ev", ["sehir-datca"])
c("d036", "phrase", "su altı fotoğrafçısı", ["es-mert"])
c("d037", "phrase", "gemi acentesi", ["kardes-cem"])
c("d038", "phrase", "damla sulama", ["ev-bahce"])
c("d039", "phrase", "HEPA filtreli süpürge", ["toz-alerjisi"])
c("d040", "phrase", "katlanır bisiklet", ["bisiklet-is"])
c("d041", "phrase", "bağ evi", ["tatil-bozcaada"])
c("d042", "phrase", "siyah beyaz film", ["fotograf-analog"])

# paraphrase — başka sözcük, başka kavram
c("d043", "paraphrase", "ikametgâhının bulunduğu yarımada", ["sehir-datca"])
c("d044", "paraphrase", "toprağa dikili meyve veren bitkiler", ["ev-bahce"])
c("d045", "paraphrase", "hayat arkadaşının gündüz mesleği", ["es-mert"])
c("d046", "paraphrase", "çocuğunun hafta sonu sporu", ["oglu-aras"])
c("d047", "paraphrase", "evcil hayvanının sağlık durumu", ["kopek-findik"])
c("d048", "paraphrase", "akraba ziyaretlerini ne sıklıkla yapıyor", ["anne-trabzon"])
c("d049", "paraphrase", "erkek kardeşinin çalıştığı yer", ["kardes-cem"])
c("d050", "paraphrase", "kimlik kartındaki tarih", ["dogum-bilgi"])
c("d051", "paraphrase", "nefes darlığına karşı sabah akşam sıktığı ilaç", ["astim-ilac"])
c("d052", "paraphrase", "yatak odasında temizlik için seçtiği cihaz", ["toz-alerjisi"])
c("d053", "paraphrase", "yakındaki yazıları seçememe sorunu", ["goz-numarasi"])
c("d054", "paraphrase", "garajdaki aracın yakıt cinsi", ["araba-clio"])
c("d055", "paraphrase", "maddi hasar güvencesinin tazelenme vakti", ["kasko-allianz"])
c("d056", "paraphrase", "işe giderken pedal çeviriyor mu", ["bisiklet-is"])
c("d057", "paraphrase", "gayrimenkul borcunun bittiği yıl", ["konut-kredisi"])
c("d058", "paraphrase", "tasarrufunu nerede değerlendiriyor", ["birikim-fon"])
c("d059", "paraphrase", "faturalar kendiliğinden ödeniyor mu", ["fatura-otomatik"])
c("d060", "paraphrase", "düzenli geliri hangi kuruma yatıyor", ["banka-is"])
c("d061", "paraphrase", "yaz sonundaki kaçamak için nerede kalacak", ["tatil-bozcaada"])
c("d062", "paraphrase", "sonbaharda hangi ülkeye gidecek", ["yurtdisi-portekiz"])
c("d063", "paraphrase", "elindeki kitabın kategorisi", ["kitap-bilimkurgu"])
c("d064", "paraphrase", "odaklanırken kulağına hangi tür müzik takıyor", ["muzik-caz"])
c("d065", "paraphrase", "haftada bir çamurla uğraştığı atölye", ["seramik-kursu"])
c("d066", "paraphrase", "eski tip makineyle kare yakalıyor", ["fotograf-analog"])
c("d067", "paraphrase", "sabahları tek başına yaptığı su sporunun kulübü", ["kurek-spor"])
c("d068", "paraphrase", "gece yatmadan önce ekranı nerede bırakıyor", ["uyku-duzeni"])
c("d069", "paraphrase", "fincanına kaç kesme şeker atıyor", ["cay-tercihi"])
c("d070", "paraphrase", "ailesinin kökü hangi ilçeye dayanıyor", ["memleket-rize"])
c("d071", "paraphrase", "kişisel yazılım işlerinde hangi dili seçti", ["dil-karari"])
c("d072", "paraphrase", "sunucuda makineleri mi yoksa hafif kutuları mı yeğliyor", ["konteyner-tercihi"])

# scope_leak
c("d073", "scope_leak", "yerel geliştirme portu kaç", ["dere-port"], scope="dere-mobil", forbidden=["kavak-port", "liman-metrik-port"])
c("d074", "scope_leak", "hangi portu dinliyor", ["kavak-port"], scope="kavak-crm", forbidden=["dere-port", "liman-metrik-port"])
c("d075", "scope_leak", "metrikler hangi porttan açılıyor", ["liman-metrik-port"], scope="liman-analitik", forbidden=["kavak-port", "dere-port"])
c("d076", "scope_leak", "dağıtım nerede yapılıyor", ["dere-deploy"], scope="dere-mobil", forbidden=["kavak-deploy-yeni", "liman-deploy"])
c("d077", "scope_leak", "canlıya nereye çıkıyor", ["kavak-deploy-yeni"], scope="kavak-crm", forbidden=["dere-deploy", "liman-deploy"])
c("d078", "scope_leak", "kümeye nasıl kuruluyor", ["liman-deploy"], scope="liman-analitik", forbidden=["kavak-deploy-yeni", "dere-deploy"])
c("d079", "scope_leak", "testler nasıl koşturuluyor", ["kavak-test"], scope="kavak-crm", forbidden=["liman-test", "dere-e2e"])
c("d080", "scope_leak", "veri ambarı ne kullanılıyor", ["liman-ambar"], scope="liman-analitik", forbidden=["kavak-db"])
c("d081", "scope_leak", "iş kayıtları nereye yazılıyor", ["liman-log"], scope="liman-analitik", forbidden=["kavak-log"])
c("d082", "scope_leak", "loglar nerede toplanıyor", ["kavak-log"], scope="kavak-crm", forbidden=["liman-log"])

# superseded
c("d083", "superseded", "şu an metinleri hangi programda yazıyor", ["editor-yeni"], forbidden=["editor-eski"])
c("d084", "superseded", "kabuğu ne", ["kabuk-yeni"], forbidden=["kabuk-eski"])
c("d085", "superseded", "terminalde hangi yazı tipi var", ["font-yeni"], forbidden=["font-eski"])
c("d086", "superseded", "sabahları şu sıralar ne içiyor", ["icecek-yeni"], forbidden=["icecek-eski"])
c("d087", "superseded", "hangi telefonu kullanıyor", ["telefon-yeni"], forbidden=["telefon-eski"])
c("d088", "superseded", "sunucuları neyle izliyor", ["izleme-yeni"], forbidden=["izleme-eski"])
c("d089", "superseded", "kavak nereye deploy ediliyor", ["kavak-deploy-yeni"], scope="kavak-crm", forbidden=["kavak-deploy-eski"])
c("d090", "superseded", "hangi paket yöneticisi kullanılıyor", ["dere-paket-yeni"], scope="dere-mobil", forbidden=["dere-paket-eski"])

# abstention
c("d091", "abstention", "at biniciliği yapıyor mu", [], negative=True)
c("d092", "abstention", "piyano dersi alıyor mu", [], negative=True)
c("d093", "abstention", "Kapadokya balon turu", [], negative=True)
c("d094", "abstention", "basketbol maçı bileti", [], negative=True)
c("d095", "abstention", "İtalyanca kursuna gidiyor mu", [], negative=True)
c("d096", "abstention", "yoga dersi", [], negative=True)
c("d097", "abstention", "kamp çadırı aldı mı", [], negative=True)
c("d098", "abstention", "ikinci çocuk düşünüyor mu", [], negative=True)
c("d099", "abstention", "kedi sahiplenmeyi düşünüyor mu", [], negative=True)
c("d100", "abstention", "karavan tatili planı", [], negative=True)


def main():
    keys = [x["key"] for x in N]
    assert len(keys) == len(set(keys)), "yinelenen anahtar"
    tagless = {"version": 1, "now": NOW, "projects": PROJECTS,
               "filler": CORPUS["filler"], "common_suffix": "", "sources": {},
               "notes": [{k: x[k] for k in ("key", "kind", "text", "scope", "entity", "attribute",
                                            "pattern", "why_wrong", "state", "due") if k in x}
                         for x in N]}
    (HERE / "corpus.json").write_text(json.dumps(CORPUS, ensure_ascii=False, indent=1), encoding="utf-8")
    (HERE / "corpus-etiketsiz.json").write_text(json.dumps(tagless, ensure_ascii=False, indent=1), encoding="utf-8")
    (HERE / "cases.json").write_text(json.dumps({"version": 1, "cases": CASES}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(N)} not, {len(CASES)} vaka yazıldı")


if __name__ == "__main__":
    main()
