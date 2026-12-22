"""Append-only denetim günlüğü ve sayaçlar (D8, D9).

- `log/YYYY-MM-DD.jsonl`: her yazma/karar satırı; zorunlu altı alan nullable değil.
- `log/counters-YYYY-MM-DD.jsonl`: `{ts, name, value, labels}`; tanımsız sayaç adı istisnadır. Sürüm 0.133.2 ve öncesinin
  tek dosyası `log/counters.jsonl` yerinde kalır ve hep okunur (S-187).

Sayaç yazımı başarısız olursa işlem durmaz ama stderr'e AÇIK hata basılır.
Bu modül YAPMAZ: kayıt doğrulamaz, indekse dokunmaz.
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from . import _io

ESKI_SAYAC = "counters.jsonl"  # eski sürümde kalan cihaz buraya yazmayı sürdürür: silinmez, taşınmaz, hep okunur
SAYAC_ADI = re.compile(r"counters-(\d{4}-\d{2}-\d{2})\.jsonl")
SAYAC_YOLU = "log/counters-*.jsonl"  # iletilerde gösterilen ad
_TARIH = re.compile(r"\d{4}-\d{2}-\d{2}")

COUNTERS = {
    "stale_oran": "doctor kaynak taraması; stale+missing / file-kaynaklı",
    "omitted_total": "bütçeye sığmayan öğe",
    "failopen_total": "turu durdurmayan her arıza",
    "vector_fallback": "vektör yanıtı alınamadığı için yalnız sözcüksel aramayla tamamlanan sorgu",
    "inject_fail": "enjeksiyon adaptörü hatası",
    "lock_conflict": "kilit yarışını kaybeden yazma",
    "lock_recovered": "ölü sahibin kilidi devralındı",
    "index_lag_seconds": "indeks geride kalması",
    "index_fail": "yazma sonrası indeks güncellemesi başarısız",
    "proposals_open": "açık öneri sayısı",
    "gate_blocked": "kapı reddi",
    "recall_p95_ms": "recall süresi",
    "injection_echo": "enjekte metnin geri yazılma denemesi",
    "echo_override": "kullanıcı yazımıyla geçen yankı",
    "write_rejected": "doğrulama reddi",
    "write_noop": "aynı içerik, dosya üretilmedi",
    "llm_judged": "LLM gece denetimi bir çifti değerlendirdi (S-67)",
    "kart_judged": "kart bakımı bir kaydı değerlendirdi (S-86)",
    "doktor_bakim": "gece doktor bakımı bir kaydı ya da pinned durumunu düzeltti (S-120)",
    "write_similar": "yazılan kayda yakın aktif kayıt uyarısı verildi (S-66)",
    "ders_esleme_devir": "geçersiz kılınan dersin ders-esleme girdisi yeni kimliğe kopyalandı",
    "dev_mode_on": "geliştirme modu bir depoda açıldı (S-96)",
    "decision_gate_on": "ayar dosyası düzenlenince karar kapısı notu verildi (S-113)",
    "dev_test_gate": "kod son testten sonra değişti, tur sonunda test hatırlatıldı (S-96)",
    "otonom_gecis": "otonom modda tek dokunuşluk komut kapıdan aracısız geçti (S-161)",
    "auto_episode": "oturum sonu otomatik episode",
    "kaynak_esnetildi": "S-165: ajan yazımının dosya kaynağı doğrulanamadı, kayıt araç kaynağıyla yazıldı",
    "zamanla_calisti": "S-165: zamanlanmış görev çalıştı (etiket: ad, ok)",
    "session_end": "SessionEnd kancası çalıştı",
    "session_idle": "SessionIdle (oturum açık, uzun süre boşta) kancası çalıştı",
    "views_fail": "tur sonu görünüm üretimi başarısız (tur durmadı)",
    "manual_interventions": "elle müdahale",
    "self_healed": "otomatik onarım",
    "private_stripped": "<private> blok çıkarıldı",
    "git_fail": "vault git commit'i başarısız (iş durmadı)",
    "uyari_cozuldu": "S-152: sayaç uyarısı kanıtla kapatıldı (etiket: uyari, kanit, olay)",
    "tamper_detected": "authored kayıt ya da korumalı yapılandırma kapı dışından değişmiş; commit'e alınmadı",
    "secret_blocked": "gizli bilgi taşıyan ya da taranamayan dosya tur sonu commit'ine alınmadı",
    "lock_timeout": "oturum kilidi süresinde alınamadı; kanca kilitsiz çalıştı (durum kaydedilmedi)",
    "commit_deferred": "commit ertelendi (kanca bütçesi yetmedi ya da .git salt okunur: sandbox); sonraki tura kaldı",
    "auto_sync_spawn": "otomatik senkron için ayrık süreç başlatıldı (S-61)",
    "baslangic_cekim": "oturum başında uzak değişiklikler kart kurulmadan çekildi (S-69; etiket: sonuç)",
    "github_kur": "GitHub kurulumu/otomatik senkron onayı sonucu (onaylandı/reddedildi/hata)",
    "uzak_onay": "uzak onay (Telegram düğme / düğme + kod) olayı: açıldı/onaylandı/reddedildi/yanlış kod/kilit/süre doldu",
    "iste": "S-144: ajanın onay gerektiren komutu kullanıcıya soruldu (sonuç onay/ret/degisti, düzey dugme/pin)",
    "otonom_onay": "S-150: otonom mod bir onay sorusunu sormadan evet saydı (etiket: tur, duzey, komut)",
    "senkron_hedef_red": "S-151: kasa gönderimi sabitlenmiş depodan başka yere gideceği için reddedildi",
    "proposal_decided": "öneri etkileşimsiz insan kanalından (Telegram düğmesi) onaylandı/reddedildi",
}

LOG_REQUIRED = ("turn_id", "op", "id", "path", "content_hash", "policy_sha256")


def log_path(vault: Path, p: str) -> str:
    """Günlük satırındaki yol: vault içindeyse vault'a göreli, ev dizinindeyse `~/…`, değilse olduğu
    gibi. Günlük git ile izlenir ve push edilebilir; mutlak ev yolu kullanıcı adını ve düzeni sızdırır.
    Göreli yollar köken doğrulamasını (`index.provenance_problem`) değiştirmez: o zaten göreli yol arar."""
    if not isinstance(p, str) or not p or p == "-" or not os.path.isabs(p):
        return p
    norm = os.path.normpath(p)
    home = os.path.expanduser("~")
    bases = [(os.path.abspath(str(vault)), "")]
    if os.path.isabs(home):
        bases.append((home, "~/"))
    for base, prefix in bases:
        try:
            rel = os.path.relpath(norm, base)
        except (OSError, ValueError):
            continue
        if rel == os.curdir:
            return prefix.rstrip("/") or "."
        if rel != os.pardir and not rel.startswith(os.pardir + os.sep):
            return prefix + Path(rel).as_posix()
    return p


# Windows CRT'de O_APPEND atomik değildir (sona git + yaz iki adım): eşzamanlı eklemeler üst üste yazar.
_NT = os.name == "nt"


# Taşınmış (eski) kasa klasörünün işareti (S-129; adı `kasa.TASINDI` ile aynı, döngüsel içe aktarma olmasın diye burada).
_TASINDI = ".bellek-tasindi.json"


def _tasinmis_hedef(path: Path) -> Path | None:
    """`<kasa>/log/<ad>` taşınmış bir kasadaysa satırın gideceği yer (0.81.1). Eski klasörde açık kalmış bir oturumun
    (kapı kancası, MCP sunucusu, eski motor) günlük satırı eski klasöre yazılmaz: yeni kasa sağlamsa oraya eklenir,
    değilse satır düşer. Aksi hâlde eski klasör değişmiş sayılır ve doğrulanmış taşımanın silinmesi ertelenirdi (S-131)."""
    kasa_dizini = path.parent.parent
    isaret = kasa_dizini / _TASINDI
    if not os.path.exists(isaret):
        return path
    try:
        yeni = Path(json.loads(isaret.read_text(encoding="utf-8"))["yeni"]).expanduser()
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if yeni.resolve() == kasa_dizini.resolve() or not (yeni / ".bellek-vault").exists() or (yeni / _TASINDI).exists():
        return None
    return yeni / path.parent.name / path.name


def _append_line(path: Path, obj: dict) -> None:
    hedef = _tasinmis_hedef(Path(path))
    if hedef is None:
        return
    path = hedef
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    if not _NT:
        _append_bytes(path, line)
        return
    from .locking import LockTimeout, WaitLock
    try:
        # `log/x.jsonl` → vault/.locks/append.lock (git dışı); kısa kritik bölüm, 5 sn'den uzun beklenmez.
        with WaitLock(Path(path).parent.parent / ".locks" / "append.lock", timeout=5.0):
            _append_bytes(path, line)
    except LockTimeout:
        _append_bytes(path, line)  # satırı düşürmekten iyidir (fail-open)


def _append_bytes(path: Path, line: bytes) -> None:
    # 0600: günlük oturum kimliklerini, yolları ve sayaç etiketlerini taşır. İzin yalnız YENİ dosyaya uygulanır;
    # var olan gevşek dosyayı doctor bildirir, `--fix-safe` sıkılaştırır (git yalnız çalıştırma bitini saklar).
    fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | _io.O_BINARY, 0o600)
    try:
        os.write(fd, line)
        os.fsync(fd)
    finally:
        os.close(fd)


def log_event(vault: Path, ts: str, record: dict) -> None:
    missing = [k for k in LOG_REQUIRED if record.get(k) in (None, "")]
    if missing:
        raise ValueError(f"log satırı eksik alan: {missing}")
    row = dict(record)
    if isinstance(row.get("path"), str):
        if row.get("op") == "gate":
            from . import gate
            row["path"] = gate.safe_log_path(log_path(vault, gate.safe_log_path(row["path"])))
        else:
            row["path"] = log_path(vault, row["path"])
    _append_line(Path(vault) / "log" / f"{ts[:10]}.jsonl", {"ts": ts, **row})


def sayac_dosyasi(ts: str) -> str:
    """Satırın yazılacağı dosya. Tarihi okunamayan satır eski dosyaya gider: kaybolmaz, günlük dosyanın tarih
    denetimini de bozmaz."""
    gun = str(ts)[:10]
    return f"counters-{gun}.jsonl" if _TARIH.fullmatch(gun) else ESKI_SAYAC


def sayac_yolu_mu(rel: str) -> bool:
    """Vault'a göreli yol bir sayaç dosyası mı (eski ya da günlük)."""
    ust, _, ad = rel.rpartition("/")
    return ust == "log" and (ad == ESKI_SAYAC or SAYAC_ADI.fullmatch(ad) is not None)


def count(vault: Path, ts: str, name: str, value: float = 1, **labels) -> None:
    if name not in COUNTERS:
        raise KeyError(f"tanımsız sayaç: {name}")
    try:
        _append_line(Path(vault) / "log" / sayac_dosyasi(ts),
                     {"ts": ts, "name": name, "value": value, "labels": labels})
    except OSError as e:
        print(f"bellek: sayaç yazılamadı ({name}): {e}", file=sys.stderr)


def read_counters(vault: Path, since: str | None = None, metin: str | None = None) -> list[dict]:
    """Eski dosya ile günlük dosyaların satırları, zamana göre sıralı. `since` (ISO zaman ya da tarih): o günden önceki
    günlük dosyalar okunmaz; eski dosya her zaman okunur, bu yüzden daha eski satır da dönebilir. `metin`: yalnız bu
    parçayı taşıyan satırlar çözümlenir. Zamanı okunamayan satır dosyada kendinden öncekinin yanında kalır."""
    d = Path(vault) / "log"
    if not d.is_dir():
        return []
    gunler = sorted(p for p in d.glob("counters-*.jsonl")
                    if (m := SAYAC_ADI.fullmatch(p.name)) and not (since and m.group(1) < since[:10]))
    out: list[tuple[str, dict]] = []
    for p in (d / ESKI_SAYAC, *gunler):
        try:
            satirlar = p.read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            continue
        son = ""
        for n, line in enumerate(satirlar, 1):
            if not line.strip() or (metin is not None and metin not in line):
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                print(f"bellek: {p.name}:{n} bozuk satır atlandı", file=sys.stderr)
                continue
            ts = row.get("ts") if isinstance(row, dict) else None
            if isinstance(ts, str) and _TARIH.match(ts):
                son = ts
            out.append((son, row))
    out.sort(key=lambda x: x[0])  # kararlı: aynı saniyedeki satırlar yazılış sırasında kalır
    return [row for _, row in out]


def iter_log(vault: Path, since: str | None = None):
    """`since` (ISO zaman ya da tarih): yalnız o günden itibaren adlandırılmış dosyalar okunur. Satır
    `log/<ts[:10]>.jsonl` dosyasına yazıldığı için `ts >= since` olan her satır bu dosyalardadır."""
    d = Path(vault) / "log"
    if not d.is_dir():
        return
    for p in sorted(d.glob("????-??-??.jsonl")):
        if since and p.stem < since[:10]:
            continue
        for n, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            if line.strip():
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    print(f"bellek: {p.name}:{n} bozuk satır atlandı", file=sys.stderr)
