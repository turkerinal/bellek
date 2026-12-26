"""Salt okunur yerel canlı izleme web sunucusu (`bellek web izle`).

Yalnız `127.0.0.1:<rastgele port>` üzerinde dinler (dış ağa açılmaz, dış kaynak yüklemez, eylem/onay düğmesi yoktur).

Güvenlik modeli:
- Açılışta tek kullanımlık 256-bit belirteçli bir giriş adresi (`/giris/<belirteç>`) üretilir. İlk geçerli GET
  isteğinde belirteç tüketilir ve `HttpOnly; SameSite=Strict; Path=/` çerezine çevrilir (`303 See Other` -> `/`).
- Her istekte `Host` tam eşleşmesi (`127.0.0.1:<port>`), `Origin` ve `Sec-Fetch-Site` denetimi uygulanır.
- Yalnız `GET` kabul edilir; POST/PUT/DELETE/vb. `405 Method Not Allowed` ile reddedilir.
- Her yanıtta `Cache-Control: no-store`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`,
  `X-Content-Type-Options: nosniff` ve sayfa başına rastgele nonce'lı sıkı CSP bulunur.
- Sayfadan/koşudan gelen bütün metinler yalnız `textContent` ile basılır; ham HTML üretilmez.
- İzleyici sayfası kapanınca SSE bağlantısı düşer, AF_UNIX aboneliği hemen kapanır ve tarayıcı akışı durur.
  Sunucu Ctrl-C ile ya da izleyicisiz 30 dk sonra kendiliğinden kapanır.
"""

from __future__ import annotations

import contextlib
import hmac
import http.cookies
import http.server
import json
import secrets
import select
import socket
import struct
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import web_canli

LOOPBACK = "127.0.0.1"
BOSTA_SURE = 1800.0          # izleyicisiz 30 dk sonra kapanır
_CEREZ_ADI = "bellek_izle_{}"  # çerez port ayırmaz: iki izleme sayfası birbirinin çerezini ezmesin
_KARE_TAVANI = 2 * 1024 * 1024
_JPEG_BAS = b"\xff\xd8\xff"

_HTML_SABLON = """<!doctype html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>bellek — Canlı İzleme</title>
<style nonce="__NONCE__">
:root {
  color-scheme: light dark;
  --bg: #f6f7f9;
  --panel: #ffffff;
  --panel-alt: #f0f2f6;
  --border: #d8dde6;
  --text: #161b22;
  --muted: #57606a;
  --accent: #0969da;
  --ok: #1a7f37;
  --warn: #9a6700;
  --warn-bg: #fff8c5;
  --err: #cf222e;
  --err-bg: #ffebe9;
  --badge-bg: #eaeef2;
  --stage: #0d1117;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117;
    --panel: #161b22;
    --panel-alt: #1c222b;
    --border: #30363d;
    --text: #e6edf3;
    --muted: #8b949e;
    --accent: #58a6ff;
    --ok: #3fb950;
    --warn: #d29922;
    --warn-bg: #3b2d0a;
    --err: #f85149;
    --err-bg: #3c1618;
    --badge-bg: #21262d;
    --stage: #05070a;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
  background: var(--bg);
  color: var(--text);
  line-height: 1.45;
}
header {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 12px 16px;
  background: var(--panel);
  border-bottom: 1px solid var(--border);
}
.baslik {
  display: flex;
  align-items: center;
  gap: 10px;
  font-weight: 600;
  font-size: 16px;
}
.etiket {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  background: var(--badge-bg);
  color: var(--muted);
}
.etiket.calisiyor { color: var(--ok); }
.etiket.onay { background: var(--warn-bg); color: var(--warn); }
.etiket.hata { background: var(--err-bg); color: var(--err); }
.secim-kutu {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
}
.secim-kutu[hidden] { display: none; }
select {
  background: var(--panel-alt);
  color: var(--text);
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 5px 10px;
  font-size: 13px;
  max-width: 300px;
}
main {
  max-width: 1400px;
  margin: 0 auto;
  padding: 14px;
  display: grid;
  grid-template-columns: minmax(0, 1.55fr) minmax(300px, 1fr);
  gap: 14px;
}
@media (max-width: 860px) {
  main { grid-template-columns: 1fr; padding: 10px; }
}
.kart {
  background: var(--panel);
  border: 1px solid var(--border);
  border-radius: 10px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
.kart-bas {
  padding: 10px 14px;
  border-bottom: 1px solid var(--border);
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  font-size: 13px;
}
.adres-satir {
  padding: 8px 14px;
  background: var(--panel-alt);
  border-bottom: 1px solid var(--border);
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 12px;
  word-break: break-all;
  color: var(--muted);
}
.bilgi-serit {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  padding: 8px 14px;
  border-bottom: 1px solid var(--border);
  font-size: 12px;
  color: var(--muted);
}
.sahne {
  position: relative;
  background: var(--stage);
  aspect-ratio: 16 / 10;
  min-height: 220px;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 12px;
}
.sahne img {
  max-width: 100%;
  max-height: 100%;
  width: auto;
  height: auto;
  display: block;
  object-fit: contain;
}
.sahne img[hidden] { display: none; }
.yer-tutucu {
  color: #c9d1d9;
  font-size: 14px;
  text-align: center;
  max-width: 44ch;
  padding: 16px;
}
.yer-tutucu[hidden] { display: none; }
.uyari-bant {
  padding: 9px 14px;
  font-size: 13px;
  border-top: 1px solid var(--border);
  background: var(--warn-bg);
  color: var(--warn);
}
.uyari-bant[hidden] { display: none; }
.adimlar {
  list-style: none;
  margin: 0;
  padding: 0;
  overflow-y: auto;
  max-height: 68vh;
}
@media (max-width: 860px) {
  .adimlar { max-height: 46vh; }
}
.adim {
  padding: 9px 14px;
  border-bottom: 1px solid var(--border);
  font-size: 13px;
}
.adim:last-child { border-bottom: none; }
.adim-ust {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 3px;
  font-size: 11px;
  color: var(--muted);
}
.adim-ozet {
  word-break: break-word;
}
.adim-url {
  margin-top: 2px;
  font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
  font-size: 11px;
  color: var(--muted);
  word-break: break-all;
}
.bos-liste {
  padding: 20px 14px;
  color: var(--muted);
  font-size: 13px;
  text-align: center;
}
</style>
</head>
<body>
<header>
  <div class="baslik">
    <span>bellek · Canlı İzleme</span>
    <span class="etiket">Salt okunur</span>
    <span id="durum-etiket" class="etiket">Bekleniyor</span>
  </div>
  <div id="secim-kutu" class="secim-kutu" hidden>
    <label for="is-sec">İş:</label>
    <select id="is-sec" aria-label="İzlenecek web işi"></select>
  </div>
</header>
<main>
  <section class="kart" aria-label="Canlı görüntü">
    <div class="kart-bas">
      <strong id="sayfa-baslik">Çalışan web görevi bekleniyor</strong>
      <span id="kare-bilgi" class="etiket">Görüntü yok</span>
    </div>
    <div id="adres" class="adres-satir">—</div>
    <div id="bilgi-serit" class="bilgi-serit"></div>
    <div class="sahne">
      <img id="kare" alt="Tarayıcı canlı görüntüsü" hidden>
      <div id="goruntu-mesaj" class="yer-tutucu">Çalışan web görevi bekleniyor; başlayınca kendiliğinden bağlanacak.</div>
    </div>
    <div id="onay-bant" class="uyari-bant" hidden></div>
    <div id="engel-bant" class="uyari-bant" hidden></div>
  </section>
  <section class="kart" aria-label="Adım listesi">
    <div class="kart-bas">
      <strong>Adımlar</strong>
      <span id="adim-sayi" class="etiket">0</span>
    </div>
    <ol id="adimlar" class="adimlar"></ol>
  </section>
</main>
<script type="application/json" id="ayar" nonce="__NONCE__">__AYAR__</script>
<script nonce="__NONCE__">
(function () {
  "use strict";
  const ayar = JSON.parse(document.getElementById("ayar").textContent || "{}");
  const hedef = ayar.hedef || null;

  const durumEl = document.getElementById("durum-etiket");
  const secimKutu = document.getElementById("secim-kutu");
  const isSec = document.getElementById("is-sec");
  const baslikEl = document.getElementById("sayfa-baslik");
  const kareBilgiEl = document.getElementById("kare-bilgi");
  const adresEl = document.getElementById("adres");
  const bilgiSerit = document.getElementById("bilgi-serit");
  const kareImg = document.getElementById("kare");
  const goruntuMesaj = document.getElementById("goruntu-mesaj");
  const onayBant = document.getElementById("onay-bant");
  const engelBant = document.getElementById("engel-bant");
  const adimSayiEl = document.getElementById("adim-sayi");
  const adimlarEl = document.getElementById("adimlar");

  const TUR_AD = {
    sayfa: "Sayfa",
    oku: "Okuma",
    eylem: "Eylem",
    onay_bekliyor: "Onay",
    engellenen: "Engel",
    bitis: "Bitiş"
  };

  let aktifKosu = null;
  let aktifKaynak = null;
  let sonKayit = null;
  let sonOlaySayi = -1;
  let sonOlayNo = -1;
  let kareYukleniyor = false;
  let bekleyenSira = null;
  let gorulenSira = 0;

  function temizle(el) {
    while (el.firstChild) el.removeChild(el.firstChild);
  }

  function durumYaz(durum, sonucOk) {
    durumEl.className = "etiket";
    if (durum === "calisiyor") {
      durumEl.classList.add("calisiyor");
      durumEl.textContent = "Çalışıyor";
    } else if (durum === "onay_bekliyor") {
      durumEl.classList.add("onay");
      durumEl.textContent = "Onay bekliyor";
    } else if (durum === "bitti") {
      if (sonucOk === false) durumEl.classList.add("hata");
      else durumEl.classList.add("calisiyor");
      durumEl.textContent = sonucOk === false ? "Bitti (tamamlanamadı)" : "Bitti";
    } else {
      durumEl.textContent = "Bekleniyor";
    }
  }

  function bilgiCiz(kayit) {
    temizle(bilgiSerit);
    if (!kayit) return;
    const ogeler = [
      "İş: " + (kayit.is_adi || "tek seferlik"),
      "Koşu: " + (kayit.kosu_no || ""),
      "Ajan: " + (kayit.ajan || ""),
      "Yetki: " + (kayit.yetki || ""),
      "Siteler: " + ((kayit.siteler || []).join(", ").replace(/^[*]$/, "bütün siteler") || "—")
    ];
    for (const metin of ogeler) {
      const sp = document.createElement("span");
      sp.className = "etiket";
      sp.textContent = metin;
      bilgiSerit.appendChild(sp);
    }
  }

  function adimlariCiz(olaylar) {
    const liste = Array.isArray(olaylar) ? olaylar : [];
    adimSayiEl.textContent = String(liste.length);
    const sonNo = liste.length > 0 ? liste[liste.length - 1].no : -1;
    if (liste.length === sonOlaySayi && sonNo === sonOlayNo && liste.length > 0) return;
    const altta = adimlarEl.scrollHeight - adimlarEl.scrollTop - adimlarEl.clientHeight < 48;
    sonOlaySayi = liste.length;
    sonOlayNo = sonNo;
    temizle(adimlarEl);
    if (liste.length === 0) {
      const bos = document.createElement("li");
      bos.className = "bos-liste";
      bos.textContent = aktifKosu ? "Henüz adım yok." : "Çalışan web görevi bekleniyor.";
      adimlarEl.appendChild(bos);
      return;
    }
    for (const o of liste) {
      const li = document.createElement("li");
      li.className = "adim";
      const ust = document.createElement("div");
      ust.className = "adim-ust";
      const tur = document.createElement("span");
      tur.className = "etiket";
      if (o.tur === "onay_bekliyor") tur.classList.add("onay");
      else if (o.durum === "yapildi" || o.durum === "tamam") tur.classList.add("calisiyor");
      else if (o.durum === "reddedildi" || o.durum === "basarisiz") tur.classList.add("hata");
      tur.textContent = TUR_AD[o.tur] || o.tur || "Olay";
      const saat = document.createElement("span");
      saat.textContent = typeof o.zaman === "string" && o.zaman.length >= 19 ? new Date(o.zaman).toLocaleTimeString("tr-TR") : "";
      ust.appendChild(tur);
      ust.appendChild(saat);
      const ozet = document.createElement("div");
      ozet.className = "adim-ozet";
      ozet.textContent = o.ozet || "";
      li.appendChild(ust);
      li.appendChild(ozet);
      if (o.url) {
        const u = document.createElement("div");
        u.className = "adim-url";
        u.textContent = o.url;
        li.appendChild(u);
      }
      adimlarEl.appendChild(li);
    }
    if (altta) adimlarEl.scrollTop = adimlarEl.scrollHeight;
  }

  function goruntuDurumuGuncelle(kayit) {
    if (!kayit) {
      kareImg.hidden = true;
      goruntuMesaj.hidden = false;
      goruntuMesaj.textContent = hedef
        ? "«" + hedef + "» işi bekleniyor; başlayınca kendiliğinden bağlanacak."
        : "Çalışan web görevi bekleniyor; başlayınca kendiliğinden bağlanacak.";
      kareBilgiEl.textContent = "Görüntü yok";
      return;
    }
    const g = kayit.goruntu || {};
    if (g.neden) {
      kareImg.hidden = true;
      goruntuMesaj.hidden = false;
      goruntuMesaj.textContent = g.neden;
      kareBilgiEl.textContent = "Yalnız adımlar";
    } else if (gorulenSira === 0) {
      kareImg.hidden = true;
      goruntuMesaj.hidden = false;
      goruntuMesaj.textContent = kayit.durum === "bitti"
        ? "İş tamamlandı."
        : "Canlı görüntü bekleniyor…";
      kareBilgiEl.textContent = kayit.durum === "bitti" ? "Bitti" : "Bağlanıyor";
    }
  }

  function durumUygula(veri) {
    const kayit = veri && veri.kayit ? veri.kayit : null;
    sonKayit = kayit;
    if (!kayit) return;
    durumYaz(kayit.durum, kayit.sonuc_ok);
    baslikEl.textContent = kayit.baslik || kayit.is_adi || "Web görevi";
    adresEl.textContent = kayit.url || "—";
    bilgiCiz(kayit);
    if (kayit.durum === "onay_bekliyor") {
      onayBant.hidden = false;
      onayBant.textContent = "Onay bekleniyor: bu sayfa salt okunurdur, yanıtı terminalden ya da Telegram'dan verin.";
    } else {
      onayBant.hidden = true;
      onayBant.textContent = "";
    }
    const eng = Array.isArray(kayit.engellenen) ? kayit.engellenen : [];
    if (eng.length > 0) {
      engelBant.hidden = false;
      engelBant.textContent = "Engellenen yan alan adları: " + eng.join(", ");
    } else {
      engelBant.hidden = true;
      engelBant.textContent = "";
    }
    goruntuDurumuGuncelle(kayit);
    adimlariCiz(veri.olaylar || []);
  }

  function kareYukle(sira) {
    if (!aktifKosu) return;
    if (kareYukleniyor) {
      bekleyenSira = sira;
      return;
    }
    kareYukleniyor = true;
    bekleyenSira = null;
    kareImg.src = "/api/kare?kosu=" + encodeURIComponent(aktifKosu) + "&s=" + encodeURIComponent(String(sira));
    kareImg.onload = function () {
      gorulenSira = sira;
      kareImg.hidden = false;
      goruntuMesaj.hidden = true;
      kareBilgiEl.textContent = "Kare #" + String(sira);
      kareYukleniyor = false;
      if (bekleyenSira !== null && bekleyenSira !== sira) {
        const sonraki = bekleyenSira;
        bekleyenSira = null;
        kareYukle(sonraki);
      }
    };
    kareImg.onerror = function () {
      kareYukleniyor = false;
      if (bekleyenSira !== null && bekleyenSira !== sira) {
        const sonraki = bekleyenSira;
        bekleyenSira = null;
        kareYukle(sonraki);
      }
    };
  }

  function baglantiyiKapat() {
    if (aktifKaynak) {
      aktifKaynak.close();
      aktifKaynak = null;
    }
  }

  function baglan(kosuNo) {
    if (aktifKosu === kosuNo && aktifKaynak) return;
    baglantiyiKapat();
    aktifKosu = kosuNo;
    sonKayit = null;
    sonOlaySayi = -1;
    sonOlayNo = -1;
    gorulenSira = 0;
    kareYukleniyor = false;
    bekleyenSira = null;
    kareImg.hidden = true;
    kareImg.removeAttribute("src");
    const es = new EventSource("/api/akis?kosu=" + encodeURIComponent(kosuNo));
    aktifKaynak = es;
    es.addEventListener("durum", function (ev) {
      try { durumUygula(JSON.parse(ev.data)); } catch (_e) {}
    });
    es.addEventListener("kare", function (ev) {
      try {
        const d = JSON.parse(ev.data);
        if (d && typeof d.sira === "number") kareYukle(d.sira);
      } catch (_e) {}
    });
    es.addEventListener("kapandi", function () {
      baglantiyiKapat();
      if (sonKayit && sonKayit.durum !== "bitti") {
        durumYaz("bitti", sonKayit.sonuc_ok);
      }
      islerYokla();
    });
    es.onerror = function () {
      if (sonKayit && sonKayit.durum === "bitti") {
        baglantiyiKapat();
      }
    };
  }

  function seciciGuncelle(kosular) {
    if (kosular.length <= 1) {
      secimKutu.hidden = true;
      temizle(isSec);
      return;
    }
    secimKutu.hidden = false;
    const eski = aktifKosu;
    temizle(isSec);
    for (const k of kosular) {
      const opt = document.createElement("option");
      opt.value = k.kosu_no;
      opt.textContent = (k.is_adi || "tek seferlik") + " · " + k.kosu_no + " (" + (k.durum || "") + ")";
      if (k.kosu_no === eski) opt.selected = true;
      isSec.appendChild(opt);
    }
  }

  isSec.addEventListener("change", function () {
    if (isSec.value) baglan(isSec.value);
  });

  async function islerYokla() {
    try {
      const r = await fetch("/api/isler", { cache: "no-store" });
      if (!r.ok) return;
      const d = await r.json();
      const hepsi = Array.isArray(d.kosular) ? d.kosular : [];
      const uygun = hedef
        ? hepsi.filter(k => k.kosu_no === hedef || k.is_adi === hedef)
        : hepsi;
      seciciGuncelle(uygun);
      if (uygun.length === 0) {
        if (!sonKayit || sonKayit.durum !== "bitti") {
          aktifKosu = null;
          baglantiyiKapat();
          durumYaz("bekleniyor", null);
          baslikEl.textContent = hedef ? "«" + hedef + "» bekleniyor" : "Çalışan web görevi bekleniyor";
          adresEl.textContent = "—";
          bilgiCiz(null);
          goruntuDurumuGuncelle(null);
          adimlariCiz([]);
        }
        return;
      }
      const halaVar = aktifKosu && uygun.some(k => k.kosu_no === aktifKosu);
      if (!halaVar || !aktifKaynak) {
        baglan(uygun[0].kosu_no);
      }
    } catch (_e) {}
  }

  window.addEventListener("pagehide", baglantiyiKapat);
  window.addEventListener("beforeunload", baglantiyiKapat);

  adimlariCiz([]);
  islerYokla();
  setInterval(islerYokla, 1500);
})();
</script>
</body>
</html>
"""


class _KosuAboneligi:
    """Tek koşunun AF_UNIX canlı akışına bağlanan paylaşımlı köprü; yalnız son kareyi tutar."""

    def __init__(self, kosu_no: str, dizin: Path | None):
        self.kosu_no = kosu_no
        self._dizin = dizin
        self._kilit = threading.Lock()
        self._kosul = threading.Condition(self._kilit)
        self.sayac = 0
        self.son_durum: dict | None = None
        self.son_kare: tuple[int, bytes] | None = None
        self.durum_surum = 0
        self.kare_surum = 0
        self.kapali = False
        self._sok: socket.socket | None = None
        self._ip: threading.Thread | None = None

    def baslat(self) -> bool:
        try:
            sok = web_canli.abone_baglan(self.kosu_no, dizin=self._dizin)
        except OSError:
            self.kapali = True
            return False
        sok.settimeout(10.0)
        self._sok = sok
        self._ip = threading.Thread(target=self._oku_dongusu, args=(sok,), daemon=True)
        self._ip.start()
        return True

    def _oku_dongusu(self, sok: socket.socket) -> None:
        try:
            while not self.kapali:
                try:
                    m = web_canli.mesaj_oku(sok)
                except TimeoutError:
                    continue
                if m is None:
                    break
                tip, veri = m
                if tip == web_canli.TIP_DURUM:
                    try:
                        d = json.loads(veri.decode("utf-8"))
                    except (UnicodeDecodeError, ValueError):
                        continue
                    if isinstance(d, dict) and isinstance(d.get("kayit"), dict):
                        with self._kilit:
                            self.son_durum = d
                            self.durum_surum += 1
                            self._kosul.notify_all()
                elif tip == web_canli.TIP_KARE and len(veri) >= 7:
                    sira = struct.unpack("!I", veri[:4])[0]
                    bayt = veri[4:]
                    if len(bayt) <= _KARE_TAVANI and bayt.startswith(_JPEG_BAS):
                        with self._kilit:
                            self.son_kare = (sira, bayt)
                            self.kare_surum = sira
                            self._kosul.notify_all()
        except OSError:
            pass
        finally:
            with contextlib.suppress(OSError):
                sok.close()
            with self._kilit:
                self.kapali = True
                self._kosul.notify_all()

    def kapat(self) -> None:
        with self._kilit:
            self.kapali = True
            sok, ip = self._sok, self._ip
            self._sok = self._ip = None
            self._kosul.notify_all()
        if sok is not None:
            with contextlib.suppress(OSError):
                sok.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                sok.close()
        if ip is not None and ip is not threading.current_thread():
            ip.join(timeout=1.5)


class _YerelHttpSunucu(http.server.ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True
    request_queue_size = 32

    def handle_error(self, *_a) -> None:
        pass


class IzleSunucu:
    """`127.0.0.1:<rastgele port>` üzerinde çalışan salt okunur canlı izleme sunucusu."""

    def __init__(self, *, hedef: str | None = None, dizin: Path | None = None,
                 bosta_sure: float = BOSTA_SURE):
        self.hedef = web_canli._tek_satir(hedef, 80) if hedef else None
        self._dizin = dizin
        self._bosta_sure = max(0.1, float(bosta_sure))
        self._giris_belirteci = secrets.token_urlsafe(32)
        self._cerez = secrets.token_urlsafe(32)
        self._giris_kullanildi = False
        self._kilit = threading.Lock()
        self._son_etkinlik = time.monotonic()
        self._etkin_sse = 0
        self._abonelikler: dict[str, _KosuAboneligi] = {}
        self._kapali = False
        self._bitti = threading.Event()
        self._srv: _YerelHttpSunucu | None = None
        self._srv_ip: threading.Thread | None = None
        self._bekci_ip: threading.Thread | None = None
        self.port = 0

    @property
    def giris_adresi(self) -> str:
        return f"http://{LOOPBACK}:{self.port}/giris/{self._giris_belirteci}"

    def _etkinlik(self) -> None:
        with self._kilit:
            self._son_etkinlik = time.monotonic()

    def _belirtec_tuket(self, gelen: str) -> bool:
        with self._kilit:
            if self._giris_kullanildi or not gelen:
                return False
            if not hmac.compare_digest(gelen, self._giris_belirteci):
                return False
            self._giris_kullanildi = True
            self._son_etkinlik = time.monotonic()
            return True

    def _cerez_gecerli(self, cookie_baslik: str | None) -> bool:
        if not cookie_baslik:
            return False
        c = http.cookies.SimpleCookie()
        try:
            c.load(cookie_baslik)
        except http.cookies.CookieError:
            return False
        m = c.get(_CEREZ_ADI.format(self.port))
        return m is not None and hmac.compare_digest(m.value, self._cerez)

    def _abone_ekle(self, kosu_no: str) -> _KosuAboneligi | None:
        yeni = None
        with self._kilit:
            if self._kapali:
                return None
            mevcut = self._abonelikler.get(kosu_no)
            if mevcut is not None and not mevcut.kapali:
                mevcut.sayac += 1
                self._etkin_sse += 1
                self._son_etkinlik = time.monotonic()
                return mevcut
            yeni = _KosuAboneligi(kosu_no, self._dizin)
            yeni.sayac = 1
            self._abonelikler[kosu_no] = yeni
            self._etkin_sse += 1
            self._son_etkinlik = time.monotonic()
        if not yeni.baslat():
            self._abone_cikar(kosu_no, yeni)
            return None
        return yeni

    def _abone_cikar(self, kosu_no: str, abone: _KosuAboneligi) -> None:
        kapatilacak = None
        with self._kilit:
            self._etkin_sse = max(0, self._etkin_sse - 1)
            self._son_etkinlik = time.monotonic()
            abone.sayac = max(0, abone.sayac - 1)
            if abone.sayac == 0:
                if self._abonelikler.get(kosu_no) is abone:
                    del self._abonelikler[kosu_no]
                kapatilacak = abone
        if kapatilacak is not None:
            kapatilacak.kapat()

    def _abone_kare(self, kosu_no: str) -> tuple[int, bytes] | None:
        with self._kilit:
            abone = self._abonelikler.get(kosu_no)
        if abone is None:
            return None
        with abone._kilit:
            return abone.son_kare

    def _sayfa_html(self, nonce: str) -> bytes:
        ayar_json = json.dumps({"hedef": self.hedef}, ensure_ascii=False).replace("</", "<\\/")
        html = _HTML_SABLON.replace("__NONCE__", nonce).replace("__AYAR__", ayar_json)
        return html.encode("utf-8")

    def _handler_sinifi(self):
        ana = self

        class Handler(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *_a) -> None:
                pass

            def _guvenlik_basliklari(self, csp: str | None = None) -> None:
                self.send_header("Cache-Control", "no-store")
                self.send_header("Pragma", "no-cache")
                self.send_header("X-Frame-Options", "DENY")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()")
                self.send_header("Content-Security-Policy",
                                 csp or "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")

            def _metin_yanit(self, kod: int, metin: str, *, ek: dict[str, str] | None = None,
                             icerik_turu: str = "text/plain; charset=utf-8", csp: str | None = None) -> None:
                govde = metin.encode("utf-8")
                self.send_response(kod)
                self._guvenlik_basliklari(csp)
                self.send_header("Content-Type", icerik_turu)
                self.send_header("Content-Length", str(len(govde)))
                self.send_header("Connection", "close")
                for k, v in (ek or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(govde)

            def _yontem_yasak(self) -> None:
                self._metin_yanit(405, "Yalnız GET desteklenir", ek={"Allow": "GET"})

            do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = do_CONNECT = do_TRACE = _yontem_yasak

            def send_error(self, code, message=None, explain=None) -> None:
                if code == 501:
                    self._yontem_yasak()
                    return
                self._metin_yanit(code, str(message or code))

            def _istek_denetle(self, sayfa_mi: bool) -> bool:
                beklenen_host = f"{LOOPBACK}:{ana.port}"
                hostlar = self.headers.get_all("Host") or []
                if len(hostlar) != 1 or hostlar[0] != beklenen_host:
                    self._metin_yanit(403, "Geçersiz Host başlığı")
                    return False
                originler = self.headers.get_all("Origin") or []
                if originler:
                    beklenen_origin = f"http://{beklenen_host}"
                    if len(originler) != 1 or originler[0] != beklenen_origin:
                        self._metin_yanit(403, "Geçersiz Origin başlığı")
                        return False
                sfs = self.headers.get("Sec-Fetch-Site")
                if sfs is not None:
                    izinli = {"same-origin", "none"} if sayfa_mi else {"same-origin"}
                    if sfs.strip().lower() not in izinli:
                        self._metin_yanit(403, "Yasak Sec-Fetch-Site başlığı")
                        return False
                return True

            def do_GET(self) -> None:
                u = urlsplit(self.path)
                yol = u.path
                sayfa_mi = yol == "/" or yol.startswith("/giris/")
                if not self._istek_denetle(sayfa_mi):
                    return
                if yol.startswith("/giris/"):
                    belirtec = yol[len("/giris/"):]
                    if "/" in belirtec or not ana._belirtec_tuket(belirtec):
                        self._metin_yanit(403, "Belirteç geçersiz ya da daha önce kullanıldı")
                        return
                    self.send_response(303)
                    self._guvenlik_basliklari()
                    self.send_header("Set-Cookie", f"{_CEREZ_ADI.format(ana.port)}={ana._cerez}; HttpOnly; SameSite=Strict; Path=/")
                    self.send_header("Location", "/")
                    self.send_header("Content-Length", "0")
                    self.send_header("Connection", "close")
                    self.end_headers()
                    return
                if not ana._cerez_gecerli(self.headers.get("Cookie")):
                    self._metin_yanit(403, "Yetkisiz erişim; tek kullanımlık adresle bağlanın")
                    return
                ana._etkinlik()
                if yol == "/":
                    nonce = secrets.token_urlsafe(18)
                    govde = ana._sayfa_html(nonce)
                    csp = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                           "img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
                    self.send_response(200)
                    self._guvenlik_basliklari(csp)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(govde)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(govde)
                    return
                if yol == "/api/isler":
                    kosular = web_canli.listele(dizin=ana._dizin)
                    govde = json.dumps({"kosular": kosular, "hedef": ana.hedef}, ensure_ascii=False).encode("utf-8")
                    self.send_response(200)
                    self._guvenlik_basliklari()
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Content-Length", str(len(govde)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(govde)
                    return
                if yol == "/api/kare":
                    sorgu = parse_qs(u.query)
                    kosu = (sorgu.get("kosu") or [""])[0]
                    if not web_canli.kosu_no_gecerli(kosu):
                        self._metin_yanit(400, "Geçersiz koşu kimliği")
                        return
                    kare = ana._abone_kare(kosu)
                    if kare is None:
                        self.send_response(204)
                        self._guvenlik_basliklari()
                        self.send_header("Content-Length", "0")
                        self.send_header("Connection", "close")
                        self.end_headers()
                        return
                    _, bayt = kare
                    self.send_response(200)
                    self._guvenlik_basliklari()
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", str(len(bayt)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    self.wfile.write(bayt)
                    return
                if yol == "/api/akis":
                    self._sse_akis(u.query)
                    return
                self._metin_yanit(404, "Bulunamadı")

            def _sse_yaz(self, satirlar: bytes) -> None:
                self.wfile.write(satirlar)
                self.wfile.flush()

            def _istemci_koptu(self) -> bool:
                try:
                    okunur, _, hatali = select.select([self.connection], [], [self.connection], 0)
                    if hatali:
                        return True
                    if okunur:
                        return self.connection.recv(1, socket.MSG_PEEK) == b""
                except OSError:
                    return True
                return False

            def _sse_akis(self, query: str) -> None:
                sorgu = parse_qs(query)
                kosu = (sorgu.get("kosu") or [""])[0]
                if not web_canli.kosu_no_gecerli(kosu):
                    self._metin_yanit(400, "Geçersiz koşu kimliği")
                    return
                abone = ana._abone_ekle(kosu)
                if abone is None:
                    self._metin_yanit(404, "Koşu bulunamadı")
                    return
                self.send_response(200)
                self._guvenlik_basliklari()
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("X-Accel-Buffering", "no")
                self.send_header("Connection", "close")
                self.end_headers()
                self.connection.settimeout(5.0)
                son_durum_surum = -1
                son_kare_surum = 0
                son_ping = time.monotonic()
                try:
                    self._sse_yaz(b": baglandi\n\n")
                    while not ana._kapali:
                        if self._istemci_koptu():
                            break
                        with abone._kilit:
                            if (abone.durum_surum == son_durum_surum
                                    and abone.kare_surum == son_kare_surum
                                    and not abone.kapali):
                                abone._kosul.wait(timeout=0.25)
                            d_surum, d_veri = abone.durum_surum, abone.son_durum
                            k_surum = abone.kare_surum
                            kapali = abone.kapali
                        if self._istemci_koptu():
                            break
                        if d_veri is not None and d_surum != son_durum_surum:
                            paket = ("event: durum\ndata: "
                                     + json.dumps(d_veri, ensure_ascii=False)
                                     + "\n\n").encode("utf-8")
                            self._sse_yaz(paket)
                            son_durum_surum = d_surum
                            son_ping = time.monotonic()
                        if k_surum > son_kare_surum:
                            paket = f'event: kare\ndata: {{"sira":{k_surum}}}\n\n'.encode("ascii")
                            self._sse_yaz(paket)
                            son_kare_surum = k_surum
                            son_ping = time.monotonic()
                        if kapali:
                            self._sse_yaz(b"event: kapandi\ndata: {}\n\n")
                            break
                        if time.monotonic() - son_ping >= 5.0:
                            self._sse_yaz(b": ping\n\n")
                            son_ping = time.monotonic()
                except (OSError, BrokenPipeError, ConnectionResetError):
                    pass
                finally:
                    ana._abone_cikar(kosu, abone)

        return Handler

    def _bosta_bekci(self) -> None:
        aralik = min(1.0, self._bosta_sure / 4.0)
        while not self._bitti.wait(aralik):
            with self._kilit:
                if self._kapali:
                    return
                bosta = self._etkin_sse == 0 and (time.monotonic() - self._son_etkinlik >= self._bosta_sure)
            if bosta:
                self.kapat()
                return

    def baslat(self) -> str:
        if not web_canli.destekleniyor():
            raise RuntimeError("canlı izleme bu sistemde desteklenmiyor (Unix soketi / AF_UNIX gerekir)")
        srv = _YerelHttpSunucu((LOOPBACK, 0), self._handler_sinifi())
        self._srv = srv
        self.port = srv.server_port
        self._son_etkinlik = time.monotonic()
        self._srv_ip = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.25},
                                        name="bellek-web-izle", daemon=True)
        self._srv_ip.start()
        self._bekci_ip = threading.Thread(target=self._bosta_bekci, name="bellek-web-izle-bekci", daemon=True)
        self._bekci_ip.start()
        return self.giris_adresi

    def bekle(self) -> None:
        try:
            while not self._bitti.wait(0.5):
                pass
        except KeyboardInterrupt:
            pass
        finally:
            self.kapat()

    def kapat(self) -> None:
        with self._kilit:
            if self._kapali:
                return
            self._kapali = True
            abonelikler = list(self._abonelikler.values())
            self._abonelikler.clear()
            srv = self._srv
            self._srv = None
        self._bitti.set()
        for a in abonelikler:
            a.kapat()
        if srv is not None:
            with contextlib.suppress(OSError):
                srv.shutdown()
            with contextlib.suppress(OSError):
                srv.server_close()
        ben = threading.current_thread()
        for ip in (self._srv_ip, self._bekci_ip):
            if ip is not None and ip is not ben:
                ip.join(timeout=2.0)

    def __enter__(self) -> "IzleSunucu":
        self.baslat()
        return self

    def __exit__(self, *_a) -> None:
        self.kapat()
