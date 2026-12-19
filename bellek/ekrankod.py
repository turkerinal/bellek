"""Ekran kodu (S-167): ajan oturumunda onay, masaüstü penceresi olmadan.

Kapı onay gereken bir komutu durdurduğunda (Claude Code) rastgele 4 haneli bir kod üretir ve onu YALNIZ kullanıcıya
gösterir: kancanın `systemMessage` alanı ekranda görünür, modelin bağlamına girmez (ölçüm 2026-12-19: model kodu ne aynı
turda ne oturum sürdürülünce gördü). Kullanıcı kodu sohbete yazar; ajan `bellek iste --kod <kod> -- <komut>` ile
çalıştırır. Telegram kuruluysa aynı istek oradan da onaylanabilir: ayrık bir süreç (`bellek iste --telegram-bekle`)
isteği Telegram'a sorar, onay gelirse bekleyen isteği onaylı işaretler. Hangisi önce gelirse o geçerlidir; ikisi de
tek kullanımlıktır.

İstek komuta ve klasöre bağlıdır (`anahtar`), 10 dakika geçerlidir, 3 yanlış kod isteği iptal eder. Kod diske düz
yazılmaz (tuzlu özet); dosyalar `.locks/onay-kod/` altındadır (korumalı yol: kapı ajanın oraya yazmasını reddeder).

Sınır (RESIDUAL-RISK): ajan kullanıcıyla aynı hesapta çalışır. Bu dosyaları ya da Claude'un oturum kaydını bilerek okuyup
4 haneyi deneyen bir model engellenmez; kod yanlışlıkla verilen onaya ve sahte talimata (prompt injection) karşı korur.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time
from pathlib import Path

OMUR = 600
DENEME = 3
# Kodu modelden gizli gösterebildiği ÖLÇÜLEN hostlar. Ötekilerde kod gösterilmez (Telegram ya da kendi terminali).
GIZLI_KANALLI = frozenset({"claude"})
# Kodu modelin de gördüğü, ama onayın KULLANICININ KENDİ MESAJINDA kodun geçmesine bağlı olduğu hostlar (S-167 ek):
# motor hostun oturum kaydında, kod verildikten sonraki bir kullanıcı mesajında kodu arar. Model kodu görse de
# kullanıcı mesajı uyduramaz; kayıt okunamazsa (biçim değişti, dosya yok) onay REDDEDİLİR, Telegram kalır.
KULLANICI_YAZAR = frozenset({"opencode"})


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


def ac(root: Path, cwd: str, betik: str, duzey: str, baslik: str, metin: str, simdi: float | None = None,
       host: str = "claude", oturum: str = "") -> tuple[str, str]:
    """Yeni bekleyen istek açar (aynı komutun eskisinin yerine). Dönüş: (anahtar, kod). Kod yalnız çağırana döner.
    `host` KULLANICI_YAZAR içindeyse onay, kodun o `oturum`da kullanıcının kendi mesajında geçmesine bağlıdır."""
    simdi = time.time() if simdi is None else simdi
    a = anahtar(cwd, betik)
    kod = f"{secrets.randbelow(10000):04d}"
    tuz = secrets.token_hex(16)
    _yaz(_yol(root, a), {"anahtar": a, "duzey": duzey, "bitis": simdi + OMUR, "deneme": 0, "tuz": tuz,
                         "ozet": _ozet(tuz, kod), "telegram_onay": False, "baslik": baslik, "metin": metin,
                         "betik": betik[:2000], "cwd": cwd, "host": host, "oturum": oturum, "verildi": simdi})
    _temizle(root, simdi)
    return a, kod


def _temizle(root: Path, simdi: float) -> None:
    try:
        for p in dizin(root).glob("*.json"):
            d = _oku(p)
            if d is None or d.get("bitis", 0) < simdi:
                p.unlink(missing_ok=True)
    except OSError:
        pass


def oku(root: Path, a: str) -> dict | None:
    return _oku(_yol(root, a))


def dogrula(root: Path, cwd: str, betik: str, kod: str | None, simdi: float | None = None) -> str:
    """`tamam` (kod doğru ya da Telegram'dan onaylı; istek tüketilir), `yanlis` (deneme sayılır), `iptal` (3. yanlış),
    `yazilmadi` (kod doğru ama kullanıcı onu kendi mesajında yazmamış: KULLANICI_YAZAR hostları; deneme sayılır),
    `bekliyor` (kod verilmedi, Telegram onayı henüz yok), `yok` (bekleyen istek yok ya da süresi doldu)."""
    return dogrula_anahtar(root, anahtar(cwd, betik), kod, simdi)


def dogrula_anahtar(root: Path, a: str, kod: str | None, simdi: float | None = None) -> str:
    simdi = time.time() if simdi is None else simdi
    p = _yol(root, a)
    d = _oku(p)
    if d is None or d.get("bitis", 0) < simdi:
        p.unlink(missing_ok=True)
        return "yok"
    if d.get("telegram_onay") is True:
        p.unlink(missing_ok=True)
        return "tamam"
    if kod is None:
        return "bekliyor"
    girilen = str(kod).strip()
    sonuc = "yanlis"
    if len(girilen) == 4 and girilen.isdigit() and hmac.compare_digest(_ozet(d["tuz"], girilen), d["ozet"]):
        if d.get("host") not in KULLANICI_YAZAR or kullanici_yazdi(d["host"], d.get("oturum", ""), girilen,
                                                                     float(d.get("verildi", 0))):
            p.unlink(missing_ok=True)
            return "tamam"
        sonuc = "yazilmadi"
    d["deneme"] = int(d.get("deneme", 0)) + 1
    if d["deneme"] >= DENEME:
        p.unlink(missing_ok=True)
        return "iptal"
    _yaz(p, d)
    return sonuc


# --- Genel yol: motorun kendi onayları (yetki, otonom, commit, öneri, GitHub kurulumu) ---
# Motor (`yetki.ask_consent`) kodu üretir ve ajana yalnız "kod gerekiyor" der; kodu kullanıcıya PostToolUse kancası
# gösterir (`systemMessage`, ölçüm 2026-12-19: modele girmez). Düz kod yalnız motor çıkışı ile kanca arasındaki
# milisaniyelerde dosyadadır; kanca gösterince siler.

def genel_anahtar(cwd: str, baslik: str, metin: str) -> str:
    return anahtar(cwd, f"onay\0{baslik}\0{metin}")


def genel_ac(root: Path, a: str, duzey: str, baslik: str, metin: str, simdi: float | None = None) -> str:
    simdi = time.time() if simdi is None else simdi
    kod = f"{secrets.randbelow(10000):04d}"
    tuz = secrets.token_hex(16)
    _yaz(_yol(root, a), {"anahtar": a, "duzey": duzey, "bitis": simdi + OMUR, "deneme": 0, "tuz": tuz,
                         "ozet": _ozet(tuz, kod), "telegram_onay": False, "baslik": baslik, "metin": metin,
                         "betik": baslik, "cwd": "", "goster": kod})
    _temizle(root, simdi)
    return kod


def gosterilecekler(root: Path) -> list[dict]:
    """Henüz gösterilmemiş kodları döndürür ve düz kodu dosyadan siler (PostToolUse kancası)."""
    out = []
    try:
        yollar = list(dizin(root).glob("*.json"))
    except OSError:
        return out
    for p in yollar:
        d = _oku(p)
        if not d or not d.get("goster") or d.get("bitis", 0) < time.time():
            continue
        out.append({"kod": d["goster"], "baslik": d.get("baslik", ""), "metin": d.get("metin", ""),
                    "duzey": d.get("duzey", "")})
        d.pop("goster", None)
        _yaz(p, d)
    return out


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


_DUZEY_ADI = {"dugme": "tek dokunuş", "pin": "PIN"}


def kanca_metni(root: Path) -> str:
    """Henüz gösterilmemiş kodlar için kullanıcıya gidecek metin ("" = yok). Kod gösterilince dosyadan silinir."""
    bekleyen = gosterilecekler(root)
    if not bekleyen:
        return ""
    from . import uzakonay
    tg = " ya da Telegram'dan onaylayın" if uzakonay.etkin() else ""
    parca = []
    for b in bekleyen:
        ozet = " ".join(str(b["metin"]).split())
        ozet = ozet if len(ozet) <= 500 else ozet[:499] + "…"
        duz = _DUZEY_ADI.get(b["duzey"], "")
        parca.append(f"🔐 bellek onay kodu: {b['kod']}\n{b['baslik']}: {ozet}\n" + (f"Düzey: {duz} · " if duz else "")
                     + f"Onaylıyorsanız kodu sohbete yazın{tg}. Onaylamıyorsanız yazmayın (10 dk sonra geçersiz).")
    return "\n\n".join(parca)


def kanca_main(argv: list[str]) -> int:
    """`bellek hook --host claude --vault V --yalniz-kod` (Claude PostToolUse, Bash). Bekleyen kod yoksa hiçbir şey
    yüklemeden çıkar (her Bash çağrısında çalışır). Kod `systemMessage` ile yalnız kullanıcıya gider: ölçüm
    2026-12-19, Claude Code 2.1.348: PreToolUse ve PostToolUse `systemMessage` modelin bağlamına girmez."""
    import sys
    try:
        sys.stdin.read() if not sys.stdin.isatty() else ""
        v = argv[argv.index("--vault") + 1] if "--vault" in argv else ""
        host = argv[argv.index("--host") + 1] if "--host" in argv else ""
        if not v or host not in GIZLI_KANALLI or not any(dizin(Path(v)).glob("*.json")):
            return 0
        metin = kanca_metni(Path(v))
        if metin:
            sys.stdout.write(json.dumps({"systemMessage": metin}, ensure_ascii=False))
    except Exception as e:  # noqa: BLE001 — fail-open: kod gösterilemezse ajan yine kodu ister, kullanıcı yeniden dener
        print(f"bellek: onay kodu gösterilemedi: {type(e).__name__}: {e}", file=sys.stderr)
    return 0


def opencode_db() -> Path:
    if os.environ.get("BELLEK_OPENCODE_DB"):
        return Path(os.environ["BELLEK_OPENCODE_DB"])
    base = os.environ.get("XDG_DATA_HOME") or os.path.join(os.path.expanduser("~"), ".local", "share")
    return Path(base) / "opencode" / "opencode.db"


def kullanici_yazdi(host: str, oturum: str, kod: str, verildi: float) -> bool:
    """Kod, `oturum`da `verildi` anından sonra gelen bir KULLANICI mesajında ayrı sözcük olarak geçiyor mu?
    OpenCode 2.x: `session_message` (type='user', data.text, time_created ms). Okunamazsa False (fail-closed)."""
    if host != "opencode" or not oturum:
        return False
    import re
    import sqlite3
    db = opencode_db()
    if not db.is_file():
        return False
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=2)
        try:
            satirlar = con.execute("select data from session_message where session_id=? and type='user' "
                                   "and time_created>=?", (oturum, int(verildi * 1000) - 1000)).fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return False
    desen = re.compile(rf"(?<!\d){re.escape(kod)}(?!\d)")
    for (veri,) in satirlar:
        try:
            metin = json.loads(veri).get("text")
        except (ValueError, AttributeError, TypeError):
            continue
        if isinstance(metin, str) and desen.search(metin):
            return True
    return False
