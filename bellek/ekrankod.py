"""Onay kodu (S-167): ajan oturumunda onay, masaüstü penceresi olmadan, bütün CLI'larda aynı yöntemle.

Kapı (ya da motorun kendi onayı) onay gereken bir işi durdurduğunda rastgele 4 haneli bir kod üretir ve onu metinde
gösterir: model de kullanıcı da görür. Onay, kodu bilmeye değil KULLANICININ KODU KENDİSİNİN YAZMASINA bağlıdır: motor
hostun kendi kullanıcı mesajı kaydında, kod verildikten sonra gelen bir mesajda kodu arar. Model kodu görse de kullanıcı
mesajı uyduramaz; sahte talimat (prompt injection) da uyduramaz. Kayıt okunamazsa (biçim değişti, dosya yok) onay
REDDEDİLİR; Telegram ve kullanıcının kendi terminali kalır. Hostun gizli kanalına (ör. Claude `systemMessage`)
dayanılmaz: bir sürüm güncellemesi onu bozabilir, metin her sürümde görünür (kullanıcı kararı 2026-12-19).

Kullanıcı mesajı kayıtları (`KAYITLAR`): Claude Code ve agy `history.jsonl` (`display`, `timestamp` ms), OpenCode
`opencode.db` (`session_message`, type='user'), Codex `history.jsonl` (`text`, `ts` sn; canlı ölçülmedi). Kaydı
bilinmeyen hostta (Hermes) kod gösterilmez: Telegram ya da kendi terminali.

Telegram kuruluysa aynı istek oradan da onaylanabilir: ayrık bir süreç (`bellek iste --telegram-bekle`) isteği
Telegram'a sorar, onay gelirse bekleyen isteği onaylı işaretler. Hangisi önce gelirse o geçerlidir; tek kullanımlık.

İstek komuta ve klasöre bağlıdır (`anahtar`), 10 dakika geçerlidir, 3 başarısız deneme isteği iptal eder. Kod diske
düz yazılmaz (tuzlu özet); dosyalar `.locks/onay-kod/` altındadır.

Sınır (RESIDUAL-RISK): ajan kullanıcıyla aynı hesapta çalışır; hostun kullanıcı mesajı kaydına bilerek sahte satır
yazan bir model engellenmez. Kod yanlışlıkla verilen onaya ve sahte talimata karşı korur.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
from pathlib import Path

OMUR = 600
DENEME = 3


def dizin(root: Path) -> Path:
    return Path(root) / ".locks" / "onay-kod"


def anahtar(cwd: str, betik: str) -> str:
    return hashlib.sha256(f"{os.path.realpath(cwd)}\0{betik.strip()}".encode("utf-8", "replace")).hexdigest()[:32]


def _ozet(tuz: str, kod: str) -> str:
    return hashlib.sha256(f"{tuz}:{kod}".encode()).hexdigest()


def _yol(root: Path, a: str) -> Path:
    return dizin(root) / f"{a}.json"


def _oku(p: Path) -> dict | None:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d if isinstance(d, dict) else None


def _yaz(p: Path, d: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8", newline="")
    os.replace(tmp, p)


# --- Kullanıcı mesajı kayıtları ---

def _ev() -> Path:
    return Path(os.path.expanduser("~"))


def _claude_gecmis() -> Path:
    if os.environ.get("BELLEK_CLAUDE_HISTORY"):
        return Path(os.environ["BELLEK_CLAUDE_HISTORY"])
    return Path(os.environ.get("CLAUDE_CONFIG_DIR") or _ev() / ".claude") / "history.jsonl"


def _agy_gecmis() -> Path:
    if os.environ.get("BELLEK_AGY_HISTORY"):
        return Path(os.environ["BELLEK_AGY_HISTORY"])
    return _ev() / ".gemini" / "antigravity-cli" / "history.jsonl"


def _codex_gecmis() -> Path:
    if os.environ.get("BELLEK_CODEX_HISTORY"):
        return Path(os.environ["BELLEK_CODEX_HISTORY"])
    return Path(os.environ.get("CODEX_HOME") or _ev() / ".codex") / "history.jsonl"


def opencode_db() -> Path:
    if os.environ.get("BELLEK_OPENCODE_DB"):
        return Path(os.environ["BELLEK_OPENCODE_DB"])
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return Path(base) / "opencode" / "opencode.db"


def _desen(kod: str):
    return re.compile(rf"(?<!\d){re.escape(kod)}(?!\d)")


def _jsonl_metinler(yol: Path, metin_k: str, zaman_k: str, ms_carpan: float, oturum_k: str, oturum: str,
                    verildi: float) -> list[str]:
    """Satır başına bir kullanıcı girdisi olan geçmiş dosyası (yalnız son ~2 MB okunur): kod verildikten sonra, o
    oturumda (iki tarafta da oturum varsa) yazılan kullanıcı metinleri. Okunamazsa boş liste (onay vermez)."""
    try:
        with open(yol, "rb") as f:
            f.seek(0, os.SEEK_END)
            boy = f.tell()
            f.seek(max(0, boy - 2_000_000))
            veri = f.read().decode("utf-8", "replace")
    except OSError:
        return []
    esik = verildi * 1000 - 1000
    out = []
    for satir in veri.splitlines():
        try:
            d = json.loads(satir)
            zaman = float(d.get(zaman_k)) * ms_carpan
        except (ValueError, TypeError, AttributeError):
            continue
        metin = d.get(metin_k)
        if zaman < esik or not isinstance(metin, str):
            continue
        if oturum and d.get(oturum_k) and d.get(oturum_k) != oturum:
            continue
        out.append(metin)
    return out


def _opencode_metinler(oturum: str, verildi: float) -> list[str]:
    import sqlite3
    db = opencode_db()
    if not db.is_file():
        return []
    sorgu = "select data from session_message where type='user' and time_created>=?"
    arg: tuple = (int(verildi * 1000) - 1000,)
    if oturum:
        sorgu += " and session_id=?"
        arg += (oturum,)
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
        try:
            satirlar = con.execute(sorgu, arg).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return []
    out = []
    for (veri,) in satirlar:
        try:
            metin = json.loads(veri).get("text")
        except (ValueError, AttributeError, TypeError):
            continue
        if isinstance(metin, str):
            out.append(metin)
    return out


KAYITLAR = {  # host → (oturum, verildi) → kullanıcının kod verildikten sonra yazdığı metinler
    "claude": lambda o, v: _jsonl_metinler(_claude_gecmis(), "display", "timestamp", 1, "sessionId", o, v),
    "agy": lambda o, v: _jsonl_metinler(_agy_gecmis(), "display", "timestamp", 1, "conversationId", o, v),
    "codex": lambda o, v: _jsonl_metinler(_codex_gecmis(), "text", "ts", 1000, "session_id", o, v),
    "opencode": _opencode_metinler,
}
KOD_HOSTLARI = frozenset(KAYITLAR)


def kullanici_yazdi(host: str, oturum: str, kod: str, verildi: float) -> bool:
    """Kod, `verildi` anından sonra gelen bir KULLANICI mesajında ayrı sözcük olarak geçiyor mu? Okunamazsa False."""
    desen = _desen(kod)
    return any(desen.search(m) for m in kullanici_metinleri(host, oturum, verildi))


def kullanici_metinleri(host: str, oturum: str, verildi: float) -> list[str]:
    """Hostun kaydından, kod verildikten sonra o oturumda kullanıcının yazdığı metinler. Okunamazsa boş (fail-closed)."""
    f = KAYITLAR.get(host)
    try:
        return list(f(oturum or "", verildi)) if f else []
    except Exception:  # noqa: BLE001 — kayıt biçimi değiştiyse onay yok
        return []


def ortam_hostu() -> tuple[str | None, str]:
    """Motorun çağrıldığı ajan CLI'ı (ortam değişkeninden) ve biliniyorsa oturumu."""
    if os.environ.get("CLAUDECODE"):
        return "claude", os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if os.environ.get("OPENCODE"):
        return "opencode", ""
    if os.environ.get("CODEX_THREAD_ID") or os.environ.get("CODEX_SANDBOX"):
        return "codex", os.environ.get("CODEX_THREAD_ID", "")
    if os.environ.get("ANTIGRAVITY_CONVERSATION_ID") or os.environ.get("ANTIGRAVITY_AGENT"):
        # agy'nin kabuğunda ANTIGRAVITY_CONVERSATION_ID vardır (canlı gözlem, agy 1.5.14; `devir.py`).
        return "agy", os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "")
    return None, ""


# --- Bekleyen istek ---

def _ac_anahtar(root: Path, a: str, duzey: str, baslik: str, metin: str, betik: str, cwd: str, host: str,
                oturum: str, simdi: float | None, komut: str | None = None) -> str:
    simdi = time.time() if simdi is None else simdi
    kod = f"{secrets.randbelow(10000):04d}"
    tuz = secrets.token_hex(16)
    _yol(root, a).with_suffix(".bitti").unlink(missing_ok=True)
    _yaz(_yol(root, a), {"anahtar": a, "duzey": duzey, "bitis": simdi + OMUR, "deneme": 0, "tuz": tuz,
                         "ozet": _ozet(tuz, kod), "telegram_onay": False, "baslik": baslik, "metin": metin,
                         "betik": betik[:2000], "cwd": cwd, "host": host, "oturum": oturum, "verildi": simdi,
                         **({"komut": komut} if komut else {})})
    _temizle(root, simdi)
    return kod


def ac(root: Path, cwd: str, betik: str, duzey: str, baslik: str, metin: str, simdi: float | None = None,
       host: str = "claude", oturum: str = "") -> tuple[str, str]:
    """Kapı yolu: komut ve klasöre bağlı yeni istek (aynı komutun eskisinin yerine). Dönüş: (anahtar, kod)."""
    a = anahtar(cwd, betik)
    return a, _ac_anahtar(root, a, duzey, baslik, metin, betik, cwd, host, oturum, simdi)


def genel_anahtar(cwd: str, baslik: str, metin: str) -> str:
    return anahtar(cwd, f"onay\0{baslik}\0{metin}")


def genel_ac(root: Path, a: str, duzey: str, baslik: str, metin: str, host: str, oturum: str = "",
             simdi: float | None = None) -> str:
    """Motor yolu (`yetki.ask_consent`: yetki, otonom, commit, öneri, GitHub kurulumu): soru metnine bağlı istek."""
    from . import uyduonay
    return _ac_anahtar(root, a, duzey, baslik, metin, baslik, os.getcwd(), host, oturum, simdi,
                       komut=uyduonay.surec_komutu())


def _tamamla(p: Path, simdi: float) -> None:
    """İstek tüketilir; anahtar `OMUR` boyunca "tamamlandı" diye hatırlanır (`<anahtar>.bitti`, içerik yalnız zaman):
    bekleme turu onayı yakalayıp komutu çalıştırdıktan sonra gelen `--kod`/`--onay-bekle` çağrısı "bekleyen istek yok,
    doğrudan çalıştır" yerine "zaten yapıldı" alır (canlı gözlem 2026-12-19: Codex ve OpenCode ikinci kez çağırdı)."""
    p.unlink(missing_ok=True)
    try:
        p.with_suffix(".bitti").write_text(f"{simdi:.0f}\n", encoding="utf-8", newline="")
    except OSError:
        pass


def tamamlandi(root: Path, a: str, simdi: float | None = None) -> bool:
    """Bu istek son `OMUR` saniye içinde onaylanıp tüketildi mi?"""
    simdi = time.time() if simdi is None else simdi
    try:
        t = float(_yol(root, a).with_suffix(".bitti").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    return simdi - t <= OMUR


def _temizle(root: Path, simdi: float) -> None:
    try:
        for p in dizin(root).glob("*.json"):
            d = _oku(p)
            if d is None or d.get("bitis", 0) < simdi:
                p.unlink(missing_ok=True)
        for p in dizin(root).glob("*.bitti"):
            try:
                eski = simdi - float(p.read_text(encoding="utf-8").strip()) > OMUR
            except (OSError, ValueError):
                eski = True
            if eski:
                p.unlink(missing_ok=True)
    except OSError:
        pass


def oku(root: Path, a: str) -> dict | None:
    return _oku(_yol(root, a))


def iptal(root: Path, a: str) -> None:
    _yol(root, a).unlink(missing_ok=True)


def dogrula(root: Path, cwd: str, betik: str, kod: str | None, simdi: float | None = None) -> str:
    """`tamam` (kod kullanıcının kendi mesajında ya da Telegram'dan onaylı; istek tüketilir), `yazilmadi` (kod doğru
    ama kullanıcı onu yazmamış; deneme sayılır), `yanlis` (deneme sayılır), `iptal` (3. başarısız deneme),
    `bekliyor` (kod verilmedi, Telegram onayı henüz yok), `yok` (bekleyen istek yok ya da süresi doldu)."""
    return dogrula_anahtar(root, anahtar(cwd, betik), kod, simdi)


def dogrula_anahtar(root: Path, a: str, kod: str | None, simdi: float | None = None) -> str:
    simdi = time.time() if simdi is None else simdi
    p = _yol(root, a)
    d = _oku(p)
    if d is None or d.get("bitis", 0) < simdi:
        p.unlink(missing_ok=True)
        return "yok"
    if d.get("telegram_onay") is True or (kod is None and d.get("kullanici_teyit") is True):
        _tamamla(p, simdi)  # Telegram ya da kullanıcının kendi mesajında yazdığı doğru kod (bekleme turu, kanca)
        return "tamam"
    if kod is None:
        return "bekliyor"
    girilen = str(kod).strip()
    sonuc = "yanlis"
    if len(girilen) == 4 and girilen.isdigit() and hmac.compare_digest(_ozet(d["tuz"], girilen), d["ozet"]):
        if d.get("kullanici_teyit") is True or kullanici_yazdi(
                str(d.get("host") or ""), str(d.get("oturum") or ""), girilen, float(d.get("verildi", 0))):
            _tamamla(p, simdi)
            return "tamam"
        sonuc = "yazilmadi"
    d["deneme"] = int(d.get("deneme", 0)) + 1
    if d["deneme"] >= DENEME:
        p.unlink(missing_ok=True)
        return "iptal"
    _yaz(p, d)
    return sonuc


def teyit_et(root: Path, kod: str, simdi: float | None = None) -> int:
    """Kanca yolu (S-167 ek 4): kanca, `bellek iste --kod NNNN` ya da `BELLEK_ONAY_KODU=NNNN` içeren komutu çalışmadan
    önce görür ve CLI'ın korumalı alanının (agy sandbox) DIŞINDA çalışır. Kodu tutan ve kullanıcının kendi mesajında
    yazdığı bekleyen isteklere `kullanici_teyit` işareti koyar; korumalı alandaki motor kullanıcı kaydını okuyamasa da
    onay geçer. Deneme saymaz, isteği tüketmez. Dönüş: işaretlenen istek sayısı."""
    simdi = time.time() if simdi is None else simdi
    girilen = str(kod).strip()
    if len(girilen) != 4 or not girilen.isdigit():
        return 0
    n = 0
    try:
        yollar = sorted(dizin(root).glob("*.json"))
    except OSError:
        return 0
    for p in yollar:
        d = _oku(p)
        if d is None or d.get("bitis", 0) < simdi or d.get("kullanici_teyit") is True:
            continue
        if not hmac.compare_digest(_ozet(str(d.get("tuz", "")), girilen), str(d.get("ozet", ""))):
            continue
        if kullanici_yazdi(str(d.get("host") or ""), str(d.get("oturum") or ""), girilen, float(d.get("verildi", 0))):
            d["kullanici_teyit"] = True
            _yaz(p, d)
            n += 1
    return n


_DORT_HANE = re.compile(r"(?<!\d)\d{4}(?!\d)")
BEKLE_TUR = 50.0  # tek bekleme turu (sn): her CLI'ın komut süre sınırının altında


def bekleme_yonergesi(kod: str, ne: str, telegram: bool, bekle: str, kodla: str, cikis: str = "") -> str:
    """S-167 ek 6: BÜTÜN CLI'larda aynı onay yönergesi. Arka plan bildirimine dayanmaz (Codex'te yok): ajan bekleme
    turunu ön planda tekrarlar; Telegram onayı ya da kullanıcının sohbete yazdığı kod gelince komut çalışır."""
    return (f"FIRST write to the user, as visible reply text (not only in your thinking) BEFORE you start waiting: "
            f"{ne}, and that to approve they must TYPE the code {kod} themselves "
            "in the chat" + (" or approve on Telegram" if telegram else "") + ". The engine accepts the code only "
            "if it appears in the user's own message; you typing or running it yourself approves nothing. THEN, in "
            f"the same turn, wait for the approval: run {bekle} in the foreground. One run waits up to 50 seconds: "
            + (cikis or "exit 0 = approved and done; exit 3 = no approval yet, run the same command again (the "
               "request is valid for 10 minutes); exit 2 = the request is closed, stop.")
            + " If the user stops your turn and types the code, "
            f"run {kodla}. 3 failed tries cancel the request.")


def yazilan_kod(root: Path, a: str) -> bool:
    """Bekleme turu (S-167 ek 6): kullanıcı kodu sohbete yazdıysa (kod verildikten sonra, o oturumda, kendi mesajında)
    isteği `kullanici_teyit` ile işaretler. Kod bilinmez (tuzlu özet): mesajlardaki 4 haneli sayılar özetle karşılaştırılır.
    Deneme saymaz. Kayıt okunamazsa (ör. CLI'ın korumalı alanı) False: onay Telegram'dan ya da `--kod` ile gelir."""
    p = _yol(root, a)
    d = _oku(p)
    if d is None or d.get("bitis", 0) < time.time():
        return False
    if d.get("kullanici_teyit") is True:
        return True
    adaylar = {s for m in kullanici_metinleri(str(d.get("host") or ""), str(d.get("oturum") or ""),
                                               float(d.get("verildi", 0))) for s in _DORT_HANE.findall(m)}
    for s in sorted(adaylar)[:50]:
        if hmac.compare_digest(_ozet(str(d.get("tuz", "")), s), str(d.get("ozet", ""))):
            d["kullanici_teyit"] = True
            _yaz(p, d)
            return True
    return False


def bekle_tur(root: Path, a: str, sure: float | None = None) -> str:
    """Tek bekleme turu: `onayli` (Telegram ya da kullanıcının yazdığı kod), `kapali` (istek yok: kodla tamamlandı,
    iptal ya da süresi doldu) ya da `bekliyor` (tur bitti, onay yok; ajan aynı komutu yeniden çalıştırır)."""
    son = time.monotonic() + max(0.0, BEKLE_TUR if sure is None else sure)
    sonraki_okuma = 0.0
    while True:
        d = oku(root, a)
        if d is None or d.get("bitis", 0) < time.time():
            return "kapali"
        if d.get("telegram_onay") is True or d.get("kullanici_teyit") is True:
            return "onayli"
        simdi = time.monotonic()
        if simdi >= sonraki_okuma:
            sonraki_okuma = simdi + 2.0
            if yazilan_kod(root, a):
                return "onayli"
        if simdi >= son:
            return "bekliyor"
        time.sleep(min(1.0, max(0.05, son - simdi)))


def telegram_onayla(root: Path, a: str) -> bool:
    p = _yol(root, a)
    d = _oku(p)
    if d is None or d.get("bitis", 0) < time.time():
        return False
    d["telegram_onay"] = True
    _yaz(p, d)
    return True


def bekliyor(root: Path, a: str) -> bool:
    d = oku(root, a)
    return d is not None and d.get("bitis", 0) >= time.time() and not d.get("telegram_onay")


def telegram_bekleyici(root: Path, a: str) -> None:
    """Telegram kuruluysa aynı isteği oradan da soran ayrık süreci başlatır (`bellek iste --telegram-bekle`)."""
    import subprocess
    from .senkron import _launcher
    subprocess.Popen([*_launcher(), "iste", "--telegram-bekle", a, "--vault", str(root)], cwd=str(root),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     start_new_session=True, close_fds=True)
