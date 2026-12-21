"""Sorgu anı yakın anlam (eşanlam) gruplarının küçük, elle seçilmiş listesi (S-137).

S-78'in 450 gruplu genel sözlüğü kör holdout'ta etkisizdi: kullanıcı çoğu kez başka KAVRAMLA sorar. Kalan dar ama
gerçek sınıf, aynı kavramın iki yaygın adıdır: Türkçe ve İngilizce ya da yerleşik yabancı karşılığı ("virüs" ↔
"zararlı yazılım", "internet" ↔ "web", "cevap" ↔ "yanıt"). Bu liste yalnız o sınıfı tutar; gruplar bilgisayar, eğitim ve
günlük kullanım sözcüklerindendir, hiçbir kişinin kasasından alınmamıştır.

Kurallar (recall._lexical uygular):
- Eşanlam sorgu teriminin ALTERNATİFİDİR; kapının saydığı terim sayısı değişmez.
- Alternatifle eşleşen terim r_idf'inin `yakin_anlam_agirlik` katıyla sayılır (asıl sözcük her zaman önde).
- Çok sözcüklü üye ("zararlı yazılım") ancak bütün terimleri kayıtta varsa eşleşir.
- Budayıcının kısalttığı ≤3 harfli kök atılır (S-78: dağıtmak→dag=dağ fixture'ı bozuyordu).
"""

from __future__ import annotations

from functools import lru_cache

from . import textnorm

# Her satır bir grup; üyeler virgülle ayrılır. Yalnız birbirinin yerine kullanılabilen adlar.
_GRUPLAR = """
virüs, zararlı yazılım, kötü amaçlı yazılım, malware
antivirüs, virüs tarayıcı
internet, web, çevrimiçi, online
cevap, yanıt
kıyas, kıyaslama, karşılaştırma, benchmark, değerlendirme
geçici, tmp, temp
şifre, parola, password
klasör, dizin, folder, directory
depo, repo, repository
sunucu, server
istemci, client
bilgisayar, pc
dizüstü, laptop
toplantı, meeting
eposta, email, mail
mesaj, ileti
görev, task
hatırlatma, hatırlatıcı, reminder
yedek, yedekleme
yetki, permission
komut, command
betik, script
belge, doküman, document
rapor, report
arama, search
tarayıcı, browser
depolama, storage
ekran görüntüsü, screenshot
ses, audio
konuşma tanıma, ses tanıma, asr, stt
seslendirme, tts
tercüme, translation
dil, language
fiyat, ücret, price
maliyet, cost
bütçe, budget
yazdırma, baskı, print, printed, printing
aydınlatma, ışıklandırma, lighting, illumination, illuminate
okuma, read, reading
ödev, assignment, homework
ders, lesson, class
tekrar, yineleme, yinelenmek, repeat, repetition
sınama, test, kontrol, check
çimlenme, filizlenme, çimlenmek, filizlenmek, germination
ödeme, payment
abonelik, subscription
kota, quota
güvenlik, security
veritabanı, veri tabanı, database
yazı tipi, yazı karakteri, font, typeface
saat dilimi, time zone, timezone
kullanıcı adı, username
hata ayıklama, debugging, debug
yapay zeka, artificial intelligence, AI
sürücü belgesi, ehliyet
kış, winter, soğuk mevsim
grafik, chart
ajan, agent
doğum günü, birthday
adres, address
görsel, resim, fotoğraf, image, photo
sohbet, chat
oturum, session
bildirim, notification, alert
zamanlanmış, cron
arka plan, background
uzak, remote
yerel, local
gizli, private
sürüm, versiyon, version
hata, error
güncelleme, update
yapılandırma, ayar, config, settings
"""


def _uye(yuzey: str) -> tuple[str, ...] | None:
    """Üyenin arama terimleri; budayıcı ≤3 harfe kısalttıysa (anlamı yitebilir) üye atılır."""
    ham = textnorm.raw_tokens(yuzey)
    terimler = textnorm.terms(yuzey)
    if not terimler:
        return None
    katli = set(ham)
    for t in terimler:
        if len(t) <= 3 and t not in katli:
            return None
    return tuple(dict.fromkeys(terimler))


@lru_cache(maxsize=1)
def _sozluk() -> tuple[tuple[tuple[str, ...], ...], ...]:
    gruplar = []
    for satir in _GRUPLAR.strip().splitlines():
        uyeler = []
        for parca in satir.split(","):
            u = _uye(parca.strip())
            if u and u not in uyeler:
                uyeler.append(u)
        if len(uyeler) >= 2:
            gruplar.append(tuple(uyeler))
    return tuple(gruplar)


def tam_ifade(query: str, terms: list[str]) -> tuple[tuple[str, ...], ...]:
    """Yalnızca sorgunun tamamını aynı sırayla kapsayan çok sözcüklü adın karşılıkları."""
    if len(terms) < 2:
        return ()
    phrase = tuple(terms)
    for group in _sozluk():
        if phrase in group and [textnorm.stem(t) for t in textnorm.raw_tokens(query)] == terms:
            return tuple(member for member in group if member != phrase)
    return ()


def alternatifler(qterms: list[str]) -> dict[str, list[tuple[str, ...]]]:
    """Sorgu terimi → alternatif terim demetleri. Çok terimli üye sorguda tamamen geçiyorsa alternatifler o
    üyenin İLK terimine bağlanır (öteki terimleri kendi başına kalır). Eşleşme yoksa boş sözlük."""
    q = set(qterms)
    out: dict[str, list[tuple[str, ...]]] = {}
    for grup in _sozluk():
        for uye in grup:
            if not set(uye) <= q:
                continue
            bas = next(t for t in qterms if t in uye)
            liste = out.setdefault(bas, [])
            for diger in grup:
                if diger != uye and not set(diger) <= q and diger not in liste:
                    liste.append(diger)
    return {k: v for k, v in out.items() if v}
