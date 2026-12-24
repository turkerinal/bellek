"""Zamanlanmış görev takvimi: doğrulama, planlı anların hesabı, üç işletim sisteminin zamanlayıcı biçimi. Saf modül.

Türler (`dogrula`): `gunluk` (saatler), `haftalik` (gunler Pzt=0 + saatler), `aralik` (her_dk), `tek` (zaman).

Kurallar:
- Saatler bu cihazın yerel saatidir. Saat farkı taşıyan `simdi` yerel saate çevrilir; farksız `simdi` yerel sayılır ve
  sonuç da farksız döner.
- `aralik` gece yarısından sayılır (her 60 dk: 00:00, 01:00, …). Böylece planlı an son koşuya ya da açılışa bağlı
  değildir: her platform ve nöbet aynı anları bilir, bilgisayar kapalıyken kaçan koşu açılışta bire iner. Süre günü
  tam bölmüyorsa günün son aralığı kısalır (her 100 dk: … 23:20, 00:00).
- Yaz saatine geçişte atlanan saat (02:30) geçişten sonraki karşılığına (03:30) kayar. systemd o günü atlar; nöbet
  koşuyu bu yüzden kaçmış görür ve yapar. Kışa geçişte iki kez yaşanan saat yalnız ilkinde planlıdır (systemd gibi).
"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

HER_EN_AZ, HER_EN_COK = 15, 1440
GUNLER = ("Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz")
_SYSTEMD_GUN = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_WIN_GUN = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
_GUN_ADI = {ad: n for n, adlar in enumerate((
    ("pzt", "pazartesi"), ("sal", "salı", "sali"), ("çar", "car", "çarşamba", "carsamba"), ("per", "perşembe", "persembe"),
    ("cum", "cuma"), ("cmt", "cts", "cumartesi"), ("paz", "pazar"))) for ad in adlar}
SAAT_RE = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9]")
_ZAMAN_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}")
_ANAHTAR = {"gunluk": {"saatler"}, "haftalik": {"gunler", "saatler"}, "aralik": {"her_dk"}, "tek": {"zaman"}}


class TakvimError(ValueError):
    pass


def _tamsayi(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def dogrula(t) -> dict:
    """Takvimi denetler ve düzenli (sıralı, yinelenmesiz) kopyasını döndürür; geçersizse TakvimError."""
    tur = t.get("tur") if isinstance(t, dict) else None
    if tur not in _ANAHTAR or set(t) - {"tur"} != _ANAHTAR[tur]:
        raise TakvimError(f"takvim geçersiz: {t!r}")
    if tur == "aralik":
        if not _tamsayi(t["her_dk"]) or not HER_EN_AZ <= t["her_dk"] <= HER_EN_COK:
            raise TakvimError(f"aralık {HER_EN_AZ}-{HER_EN_COK} dakika olmalı")
        return {"tur": tur, "her_dk": t["her_dk"]}
    if tur == "tek":
        z = t["zaman"]
        try:
            if not isinstance(z, str) or not _ZAMAN_RE.fullmatch(z):
                raise ValueError
            datetime.fromisoformat(z)
        except ValueError:
            raise TakvimError("tek seferlik zaman YYYY-MM-DD ve HH:MM biçiminde, var olan bir gün olmalı") from None
        return {"tur": tur, "zaman": z}
    saatler = t["saatler"]
    if not isinstance(saatler, list) or not saatler or not all(
            isinstance(s, str) and SAAT_RE.fullmatch(s) for s in saatler):
        raise TakvimError("saat HH:MM biçiminde olmalı (ör. 09:00 ya da 09:00,18:00)")
    out = {"tur": tur, "saatler": sorted(set(saatler))}
    if tur == "haftalik":
        gunler = t["gunler"]
        if not isinstance(gunler, list) or not gunler or not all(_tamsayi(g) and 0 <= g <= 6 for g in gunler):
            raise TakvimError("gün: pzt, sal, çar, per, cum, cmt, paz")
        out["gunler"] = sorted(set(gunler))
    return out


def olustur(*, saat: str | None = None, her_dk: int | None = None, gun: str | None = None,
            tarih: str | None = None) -> dict:
    """Komut satırı seçeneklerinden takvim."""
    if (saat is None) == (her_dk is None):
        raise TakvimError("--saat HH:MM[,HH:MM] ya da --her DK (yalnız biri)")
    if her_dk is not None:
        if gun is not None or tarih is not None:
            raise TakvimError("--gun ve --tarih yalnız --saat ile kullanılır")
        return dogrula({"tur": "aralik", "her_dk": her_dk})
    saatler = [s.strip() for s in saat.split(",")]
    if tarih is not None:
        if gun is not None:
            raise TakvimError("--tarih ile --gun birlikte kullanılmaz")
        if len(saatler) != 1:
            raise TakvimError("--tarih tek bir --saat ister")
        dogrula({"tur": "gunluk", "saatler": saatler})
        t = dogrula({"tur": "tek", "zaman": f"{tarih.strip()}T{saatler[0]}"})
        z = datetime.fromisoformat(t["zaman"])
        if _an(z) != z:
            raise TakvimError(f"{metin(t)}: yaz saatine geçişte bu saat yaşanmaz; başka saat verin")
        return t
    if gun is not None:
        gunler = [_GUN_ADI.get(g.strip().lower()) for g in gun.split(",")]
        if None in gunler:
            raise TakvimError("--gun: pzt, sal, çar, per, cum, cmt, paz (virgülle birden çok)")
        return dogrula({"tur": "haftalik", "gunler": gunler, "saatler": saatler})
    return dogrula({"tur": "gunluk", "saatler": saatler})


# ---------------------------------------------------------------- planlı anlar


def _dilimler(her_dk: int) -> list[str]:
    return [f"{dk // 60:02d}:{dk % 60:02d}" for dk in range(0, 1440, her_dk)]


def _saatler(t: dict) -> list[str]:
    return _dilimler(t["her_dk"]) if t["tur"] == "aralik" else t["saatler"]


def _an(yerel: datetime) -> datetime:
    """Yerel duvar saatinin gerçekten yaşanan karşılığı (yaz saatinde atlanan saat ileri kayar)."""
    return datetime.fromtimestamp(yerel.timestamp())


def _gunun_anlari(t: dict, gun: date) -> list[datetime]:
    if t["tur"] == "haftalik" and gun.weekday() not in t["gunler"]:
        return []
    return [_an(datetime(gun.year, gun.month, gun.day, int(s[:2]), int(s[3:]))) for s in _saatler(t)]


def _bul(t: dict, simdi: datetime, yon: int) -> datetime | None:
    t = dogrula(t)
    esik = simdi.timestamp()  # farksız `simdi` yerel sayılır

    def uygun(a: datetime) -> bool:
        return a.timestamp() <= esik if yon < 0 else a.timestamp() > esik

    if t["tur"] == "tek":
        adaylar = [a for a in (_an(datetime.fromisoformat(t["zaman"])),) if uygun(a)]
    else:
        bugun = datetime.fromtimestamp(esik).date()
        adaylar = []
        for n in range(9):  # haftalık en seyrek tür: komşu gün + 7 gün yeter
            adaylar = [a for a in _gunun_anlari(t, bugun + timedelta(days=yon * n)) if uygun(a)]
            if adaylar:
                break
    if not adaylar:
        return None
    a = (max if yon < 0 else min)(adaylar, key=datetime.timestamp)
    return a.astimezone() if simdi.tzinfo is not None else a


def beklenen_son(t: dict, simdi: datetime) -> datetime | None:
    """`simdi` dahil en son planlı an; tek seferlik işte zamanı gelmediyse None."""
    return _bul(t, simdi, -1)


def sonraki(t: dict, simdi: datetime) -> datetime | None:
    """`simdi`den sonraki ilk planlı an; tek seferlik iş geçmişse None."""
    return _bul(t, simdi, 1)


# ---------------------------------------------------------------- zamanlayıcı biçimleri


def _dakikaya_gore(saatler: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for s in saatler:
        out.setdefault(s[3:], []).append(s[:2])
    return out


def systemd_satirlari(t: dict) -> list[str]:
    """`[Timer]` satırları. `Persistent=true`: kapalıyken kaçan koşular açılışta tek koşu olur."""
    t = dogrula(t)
    if t["tur"] == "tek":
        return [f"OnCalendar={t['zaman'].replace('T', ' ')}:00", "Persistent=true"]
    gun = ",".join(_SYSTEMD_GUN[g] for g in t["gunler"]) + " " if t["tur"] == "haftalik" else ""
    return [f"OnCalendar={gun}*-*-* {'*' if len(ss) == 24 else ','.join(ss)}:{dk}:00"
            for dk, ss in _dakikaya_gore(_saatler(t)).items()] + ["Persistent=true"]


def launchd(t: dict) -> dict:
    """LaunchAgent anahtarları. launchd yıl bilmez: tek seferlik iş her yıl tetiklenir, sonraki yılları
    `zamanla.calistir` atlar."""
    t = dogrula(t)
    if t["tur"] == "tek":
        z = datetime.fromisoformat(t["zaman"])
        return {"StartCalendarInterval": {"Month": z.month, "Day": z.day, "Hour": z.hour, "Minute": z.minute}}
    gunler = [{"Weekday": (g + 1) % 7} for g in t["gunler"]] if t["tur"] == "haftalik" else [{}]
    anlar: list[dict] = []
    for dk, ss in _dakikaya_gore(_saatler(t)).items():
        saat = [{}] if len(ss) == 24 else [{"Hour": int(s)} for s in ss]
        anlar += [{**g, **s, "Minute": int(dk)} for g in gunler for s in saat]
    return {"StartCalendarInterval": anlar[0] if len(anlar) == 1 else anlar}


def schtasks_xml(t: dict) -> str:
    """Görev Zamanlayıcısı `<Triggers>` içeriği (öğe sırası Windows'un dışa aktardığı sıradır)."""
    t = dogrula(t)
    if t["tur"] == "tek":
        return f"<TimeTrigger><StartBoundary>{t['zaman']}:00</StartBoundary><Enabled>true</Enabled></TimeTrigger>"
    gun = "<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>"
    if t["tur"] == "haftalik":
        gun = ("<ScheduleByWeek><WeeksInterval>1</WeeksInterval><DaysOfWeek>"
               + "".join(f"<{_WIN_GUN[g]} />" for g in t["gunler"]) + "</DaysOfWeek></ScheduleByWeek>")
    saatler, yineleme = _saatler(t), ""
    if t["tur"] == "aralik":
        # Tetik her gece yarısı yeniden başlar; süre son dilimi kapsar, ertesi günün 00:00'ına taşmaz.
        son = 60 * int(saatler[-1][:2]) + int(saatler[-1][3:])
        if son:
            yineleme = (f"<Repetition><Interval>PT{t['her_dk']}M</Interval><Duration>PT{son + 1}M</Duration>"
                        "<StopAtDurationEnd>false</StopAtDurationEnd></Repetition>")
        saatler = ["00:00"]
    return "".join(f"<CalendarTrigger>{yineleme}<StartBoundary>2026-01-01T{s}:00</StartBoundary><Enabled>true</Enabled>"
                   f"{gun}</CalendarTrigger>" for s in saatler)


def metin(t: dict) -> str:
    t = dogrula(t)
    if t["tur"] == "aralik":
        return f"her {t['her_dk']} dk"
    if t["tur"] == "tek":
        return t["zaman"].replace("T", " ") + " (tek sefer)"
    gun = "her gün" if t["tur"] == "gunluk" else ", ".join(GUNLER[g] for g in t["gunler"])
    return f"{gun} {', '.join(t['saatler'])}"
