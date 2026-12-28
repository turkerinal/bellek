"""Kanca olaylarından ve araçların yerel depolarından salt okunur kutu özeti. Serbest metin tel biçimine girmez."""
from __future__ import annotations

import os
import re
import time
from pathlib import Path

from . import oturum_depo, secretscan, session

ARACLAR = ("opencode", "claude", "codex", "agy")
KONULAR = ("telegram", "bellek", "opencode", "claude", "codex", "agy", "python", "linux",
           "git", "github", "api", "bot", "model", "video", "ses", "veritabanı", "arayüz",
           "oturum", "cihaz", "sunucu", "yedek", "eşitle", "kota", "kurulum", "kur", "güncelle",
           "hata", "düzelt", "incele", "araştır", "denet", "derle", "test", "rapor", "belge",
           "güvenlik", "performans", "analiz", "tasarım", "plan", "yayın", "proje")
YANITLAR = ("Tamamlandı", "Testler geçti", "Testler başarısız", "Onay bekleniyor",
            "İşlem başarısız", "Düzeltildi", "Kurulum tamamlandı")


def _konular(metin):
    # Maskeden SONRA yalnız sabit sözlük etiketleri; alıntı, yol, çerez, dosya satırı yok.
    kelimeler = re.findall(r"[^\W\d_]+", secretscan.redact(metin[:2048]).lower())
    return list(dict.fromkeys(k for w in kelimeler for k in KONULAR
                              if w == k or (len(k) >= 5 and w.startswith(k))))[:4]


def baslat(st, prompt):
    st.pop("kutu_tur", None)
    if (st.get("opt_out") or st["host"] not in ARACLAR or os.getenv("BELLEK_DEVIR_DERINLIK")
            or prompt.lstrip().startswith("[bellek handoff:")):
        return
    t = int(time.time())
    st["kutu_tur"] = {"bas": t, "son": t, "konular": _konular(prompt)}


def etkinlik(st, bitis=False, yanit=None):
    tur = st.get("kutu_tur")
    if not isinstance(tur, dict) or tur.get("bitti"):
        return False
    t = int(time.time())
    if not bitis and t - tur["son"] < 30:  # her araç çağrısında dosya yazılmasın
        return False
    tur["son"] = t
    if bitis:
        tur["bitti"] = True
        if isinstance(yanit, str):
            ilk = secretscan.redact(yanit[:1024]).partition("\n")[0].strip(" .!*").casefold()
            tur["yanit"] = next((y for y in YANITLAR if y.casefold() == ilk), "")
    return True


def _klasor(ad):
    """Yalnız son ad; yol, denetim karakteri ve sır taşımaz. Uzak girdide de uygulanır."""
    if not isinstance(ad, str) or len(ad) > 255 or re.search(r"[/\\\\]", ad):
        return ""
    return secretscan.redact("".join(c for c in ad if c.isprintable())).strip()[:40]


def satir(key, arac, tur, simdi):
    """Yerel kayıt ve imzalı uzak girdiye aynı dar şemayı uygula."""
    if (not isinstance(tur, dict) or not isinstance(key, str) or not re.fullmatch("[a-f0-9]{12}", key)
            or arac not in ARACLAR or not isinstance(tur.get("konular"), list)):
        return None
    bas, son = tur.get("bas"), tur.get("son")
    if type(bas) is not int or type(son) is not int or not (0 < bas <= son <= simdi < son + 86400):
        return None
    return {"id": key, "arac": arac, "bas": bas, "son": son, "bitti": tur.get("bitti") is True,
            "konular": [k for k in tur["konular"][:4] if k in KONULAR],
            "klasor": _klasor(tur.get("klasor")),
            "yanit": tur.get("yanit") if tur.get("yanit") in YANITLAR else ""}


def topla(root: Path):
    simdi = time.time()
    adaylar = []
    for p in (root / ".index/sessions").glob("*.json"):
        try:
            if re.fullmatch("[a-f0-9]{12}", p.stem) and not p.is_symlink():
                s = p.stat()
                if s.st_mtime >= simdi - 86400 and s.st_size <= 2_000_000:
                    adaylar.append((s.st_mtime, p.stem))
        except OSError:
            continue
    sonuc = []
    for _, key in sorted(adaylar, reverse=True)[:100]:
        st = session.load(root, key)
        r = satir(key, st.get("host"), st.get("kutu_tur"), simdi)
        if r and not st.get("opt_out"):
            sonuc.append(r)
    gorulen = {r["id"] for r in sonuc}
    for arac, sid, ad, bas, son, bitti, ilk in oturum_depo.tara(root, int(simdi) - 86400):
        key = session.session_key(sid)
        if key in gorulen or session.load(root, key).get("opt_out"):
            continue
        r = satir(key, arac, {"bas": bas, "son": min(son, int(simdi)), "bitti": bitti, "konular": _konular(ilk),
                              "klasor": ad}, simdi)
        if r:
            gorulen.add(key)
            sonuc.append(r)
    return sorted(sonuc, key=lambda r: (r["bitti"], -r["son"]))[:30]


def oku(kutu, simdi, acik, sinir):
    t = kutu.get("oturum_t")
    rows = kutu.get("oturumlar")
    if type(t) is not int or not 0 < t <= simdi or not isinstance(rows, list):
        return {}
    sonuc = {}
    for v in rows[:30]:
        if not isinstance(v, dict):
            continue
        r = satir(v.get("id"), v.get("arac"), v, simdi)
        if not r or r["son"] > t:
            continue
        aktif = acik and simdi - t < sinir and simdi - r["son"] < 600
        sonuc[r["id"]] = {"id": r["id"], "arac": r["arac"], "klasor": r["klasor"],
                          "baslik": (" · ".join(r["konular"]) or "Oturum") + (f" · 📁 {r['klasor']}" if r["klasor"] else ""),
                          "durum": "boşta" if r["bitti"] else "çalışıyor" if aktif else "bilinmiyor",
                          "sure": (r["son"] if r["bitti"] else t) - r["bas"],
                          "son_sn": int(simdi - r["son"]), "yanit": r["yanit"]}
    return {"oturum_sn": int(simdi - t), "oturumlar": list(sonuc.values())}
