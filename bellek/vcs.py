"""Vault'un git takibi: her hafıza değişikliği yerel bir commit'tir (kullanıcı kararı, 2026-11-13).

Vault bir git deposuysa (`bellek git init`) yazım, Stop ve SessionEnd kendiliğinden commit eder:
kim neyi ne zaman yazdı `git log` ile izlenir, yanlış bir değişiklik `git revert` ile geri alınır.
Yalnız YERELDİR: push/fetch yoktur (D2: yazma yolunda ağ yok). Git yoksa ya da commit başarısızsa
iş durmaz, `git_fail` sayılır ve stderr'e yazılır (D8). `BELLEK_NO_GIT=1` otomatik commit'i kapatır.

Bu modül YAPMAZ: authored dosya üretmez, kayıt doğrulamaz, uzak depoya dokunmaz.
"""

from __future__ import annotations

import contextlib
import errno
import contextvars
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import audit, filescan

# Türetilmiş, makineye özgü ya da sır olan yollar takip edilmez. `.bellek/kaynak` kendi deposudur.
IGNORES = (
    ".index/", ".locks/", "__pycache__/", "*.tmp", "*.bak.*",
    ".bellek/kaynak/", ".bellek/motor.prev/", ".bellek/motor.bad/", ".bellek/serve-token",
    ".bellek/live.json",  # S-72: canlı proje satırının HEAD sha'sına göre önbelleği (türetilmiş)
    ".bellek/extra/",  # S-116: ek paket klonu ve katalog notu (türetilmiş; vault git'ine girmez)
    ".bellek/surucu/",  # S-195: bu cihazda onaylanan tarayıcı sürücüsü; her cihaz kendi onayını ister
)
TIMEOUT = 20
FALLBACK_ID = ("-c", "user.name=bellek", "-c", "user.email=bellek@localhost")


def available() -> bool:
    return shutil.which("git") is not None


def is_repo(root: Path) -> bool:
    return (Path(root) / ".git").exists()


# Motorun git çağrıları vault deposunun yapılandırmasından kod ÇALIŞTIRMAZ. `.git/` git'te izlenmez
# (`git status` göstermez); oraya bırakılan kanca (`.git/hooks/pre-commit`, `core.hooksPath`) ya da
# `core.fsmonitor` komutu her otomatik commit'te/durum okumasında çalışırdı. Komut satırı `-c` depo
# yapılandırmasını ezer. Kalan bilinen yol: `filter.<ad>.clean/process` (+ `.gitattributes`) `git add`'de
# çalışır; adı serbest olduğu için burada ezilmez, doctor bildirir (`repo_exec_hazards`).
SAFE_CFG = ("-c", f"core.hooksPath={os.devnull}", "-c", "core.fsmonitor=")


# Depo/çalışma ağacı/indeks seçen ya da kod çalıştırabilen ortam değişkenleri alt sürece GEÇMEZ: bellek bir git
# kancasından/alias'ından çağrılırsa `-C <vault>` GIT_DIR tarafından ezilir, vault dosyaları başka depoya commit
# olurdu (S-74 B-1). `GIT_CONFIG_GLOBAL/NOSYSTEM`, `GIT_SSH_COMMAND`, `GIT_ASKPASS` kullanıcı ayarıdır: korunur (kasa senkronu hariç, S-151).
_DROP_ENV = frozenset({
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES",
    "GIT_COMMON_DIR", "GIT_NAMESPACE", "GIT_PREFIX", "GIT_EXTERNAL_DIFF", "GIT_CONFIG_COUNT",
    "GIT_CONFIG_PARAMETERS", "GIT_PAGER", "GIT_EDITOR", "GIT_SEQUENCE_EDITOR", "GIT_EXEC_PATH",
    "GIT_CEILING_DIRECTORIES", "GIT_DISCOVERY_ACROSS_FILESYSTEM", "GIT_IMPLICIT_WORK_TREE", "GIT_GRAFT_FILE",
    "GIT_REPLACE_REF_BASE", "GIT_QUARANTINE_PATH", "GIT_SHALLOW_FILE",
})


def clean_environ() -> dict:
    return {k: v for k, v in os.environ.items()
            if k not in _DROP_ENV and not k.startswith(("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_"))}


def _env() -> dict:
    # GIT_OPTIONAL_LOCKS=0: salt okuyan komutlar (`git status`) index'i tazelemek için index.lock ALMAZ; süre
    # dolunca kesilen bir durum okuması depoda kilit artığı bırakamaz, kullanıcının git'iyle de yarışmaz.
    return {**clean_environ(), "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C", "GIT_OPTIONAL_LOCKS": "0"}


# ---------------------------------------------------------------- zaman bütçesi
# Kanca host tarafından zaman aşımıyla öldürülür; içindeki git çağrılarının toplamı bunu aşamamalı. `budget`
# içinde her çağrının süresi kalan bütçeyle sınırlanır; bütçe yetmiyorsa çağrı hiç başlamaz (`Deferred`).
# Yazan adım (`git add` + `git commit`) en az `git_write_reserve_seconds` kalmadıkça başlamaz: commit ertelemek
# güvenlidir (sonraki tur/SessionEnd aynı değişikliği alır), yarıda kesilmek değildir. Süre yine de dolarsa git
# önce SIGTERM alır (kilit dosyalarını sinyal işleyicisinde siler), ancak yanıt vermezse öldürülür.
_DEADLINE: contextvars.ContextVar = contextvars.ContextVar("bellek_git_deadline", default=None)
MIN_SPAWN = 0.05


class Deferred(RuntimeError):
    """Kanca bütçesi git çağrısına yetmiyor: iş ertelendi, yarıda kesilmedi."""


@contextlib.contextmanager
def budget(seconds: float | None):
    """Bu blok içindeki git çağrıları en geç `seconds` sn sonra biter; iç içe bütçe dışarıdakini uzatmaz."""
    outer = _DEADLINE.get()
    mine = None if seconds is None else time.monotonic() + max(0.0, seconds)
    tok = _DEADLINE.set(mine if outer is None else (outer if mine is None else min(outer, mine)))
    try:
        yield
    finally:
        _DEADLINE.reset(tok)


def remaining() -> float | None:
    d = _DEADLINE.get()
    return None if d is None else d - time.monotonic()


def _timeout() -> float:
    left = remaining()
    if left is None:
        return TIMEOUT
    if left < MIN_SPAWN:
        raise Deferred("kanca bütçesi doldu")
    return min(TIMEOUT, left)


def _write_reserve() -> float:
    from . import constants as C
    return C.get("git_write_reserve_seconds")


def _need(seconds: float) -> None:
    left = remaining()
    if left is not None and left < seconds:
        raise Deferred(f"kanca bütçesi commit'e yetmiyor (kalan {max(0.0, left):.2f} sn)")


_SSH_BATCH: dict[str, bool] = {}  # kök → BatchMode eklensin mi (kök başına önbellek)


# S-151: kasanın ağ çağrılarını (fetch/push) başka depoya ya da başka komuta yönlendirebilen, ortamla verilen
# ayarlar. Ortam değişkeni ajana hiçbir şeye mal olmaz (`X=… bellek sync`); kasa senkronu bunları yok sayar ve
# yapılandırmayı yalnız kasanın `.git/config`inden ve kullanıcının GERÇEK ev dizininden (parola veritabanı) okur.
KASA_DIS_ORTAM = frozenset({
    "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM", "XDG_CONFIG_HOME", "GIT_SSH", "GIT_SSH_COMMAND",
    "GIT_SSH_VARIANT", "GIT_PROXY_COMMAND", "GIT_SSL_NO_VERIFY",
})


def gercek_ev() -> str | None:
    """Kullanıcının parola veritabanındaki ev dizini (HOME ortam değişkeni değil); bulunamazsa None."""
    try:
        import pwd
        ev = pwd.getpwuid(os.getuid()).pw_dir
    except (ImportError, KeyError, OSError, AttributeError):
        return None
    return ev if ev and os.path.isdir(ev) else None


def kasa_env(e: dict) -> dict:
    """`e`den kasa senkronunu yönlendirebilecek ortam ayarlarını çıkarır; HOME gerçek ev dizinine döner (S-151)."""
    e = {k: v for k, v in e.items() if k not in KASA_DIS_ORTAM}
    ev = gercek_ev()
    if ev:
        e["HOME"] = ev
    return e


def _net_env(root: Path | str | None = None, *, kasa: bool = False) -> dict:
    """Ağ çağrıları için: kullanıcı ssh'ı kendisi ayarlamadıysa (GIT_SSH/GIT_SSH_COMMAND/core.sshCommand yok) ssh
    BatchMode'da çalışır; parola/host-key istemi /dev/tty'ye düşüp kancayı bloklamaz (S-74 B-9). `core.sshCommand`
    vault deposunun kendi yapılandırmasından (`git -C <kök>`) okunur. `kasa=True`: kasa senkronu (S-151,
    `kasa_env`)."""
    e = kasa_env(_env()) if kasa else _env()
    if "GIT_SSH_COMMAND" in e or "GIT_SSH" in e:
        return e
    key = ("kasa:" if kasa else "") + (str(root) if root is not None else "")
    if key not in _SSH_BATCH:
        yer = str(root) if root is not None else ""
        cmd = ["git", "-C", yer, "config", "--get", "core.sshCommand"] if yer else ["git", "config", "--get", "core.sshCommand"]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=5, stdin=subprocess.DEVNULL, env=e)
            _SSH_BATCH[key] = not r.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            _SSH_BATCH[key] = False
    if _SSH_BATCH[key]:
        e["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"
    return e


def _run(cmd: list[str], *, data: bytes | None = None, text: bool = False,
         timeout: float | None = None, net: bool = False,
         root: Path | str | None = None) -> subprocess.CompletedProcess:
    # `timeout`: çağıranın açık süresi (ağ). Kanca bütçesi varsa yine bütçeyle sınırlanır.
    limit = _timeout() if timeout is None else (timeout if remaining() is None else min(timeout, _timeout()))
    stdin = subprocess.PIPE if data is not None else subprocess.DEVNULL
    with subprocess.Popen(cmd, stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=text,
                          encoding="utf-8" if text else None, errors="replace" if text else None,
                          env=_net_env(root) if net else _env()) as p:
        try:
            out, err = p.communicate(data, timeout=limit)
        except subprocess.TimeoutExpired:
            _stop(p)
            if limit < TIMEOUT:  # süreyi bütçe kısalttı: arıza değil, erteleme
                raise Deferred("kanca bütçesi doldu (git çağrısı süresinde bitmedi)") from None
            raise
    return subprocess.CompletedProcess(cmd, p.returncode, out, err)


def _stop(p: subprocess.Popen) -> None:
    p.terminate()  # POSIX: SIGTERM, git kilit dosyasını siler; SIGKILL'de `index.lock` artığı kalırdı
    try:
        p.communicate(timeout=2)
    except subprocess.TimeoutExpired:
        p.kill()
        p.communicate()


def _git(root: Path, *args: str, ident: bool = False, timeout: float | None = None,
         net: bool = False) -> subprocess.CompletedProcess:
    pre = FALLBACK_ID if ident and not _has_identity(root) else ()
    return _run(["git", *SAFE_CFG, *pre, "-C", str(root), *args], text=True, timeout=timeout, net=net, root=root)


def _git_bytes(root: Path, *args: str, data: bytes) -> subprocess.CompletedProcess:
    return _run(["git", *SAFE_CFG, "-C", str(root), *args], data=data)


def _has_identity(root: Path) -> bool:
    r = subprocess.run(["git", *SAFE_CFG, "-C", str(root), "config", "user.email"], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=_timeout(), stdin=subprocess.DEVNULL, env=_env())
    return r.returncode == 0 and bool(r.stdout.strip())


def ensure_ignores(root: Path) -> list[str]:
    """Eksik ignore satırlarını ekler (var olanlara dokunmaz); eklenenleri döndürür."""
    gi = Path(root) / ".gitignore"
    cur = gi.read_text(encoding="utf-8").splitlines() if gi.exists() else []
    add = [x for x in IGNORES if x not in cur]
    if add:
        body = "\n".join(cur).rstrip("\n")
        gi.write_text((body + "\n" if body else "") + "\n".join(add) + "\n", encoding="utf-8", newline="")
    return add


# Satır sonu bütünlüğü ve çok cihazlı senkron (S-59):
# - `* -text`: Windows'ta `core.autocrlf=true` varsayılandır; notlar (`file_sha256`) ve günlükler (blob
#   oid) birebir bayt özetiyle denetlendiğinden git hiçbir dosyada CRLF/LF dönüşümü yapmamalıdır. `* text
#   eol=lf` vault'taki ikili dosyaları bozabileceği, hedefli uzantı listesi ise uzantısız betikleri (`bellek`)
#   kaçırabileceği için `-text` seçildi; `diff` ve `merge` nitelikleri etkilenmez.
# - `log/*.jsonl merge=union`: aynı gün dosyasına iki cihaz satır eklediğinde çakışma işareti bırakmasın
#   (guarded: taban satırları korunmalı). Bu satır `.gitattributes` SONUNDA olmalı: aynı deseni ezen önceki
#   kural varsa son eşleşme kazanır.
ATTRIBUTES_FILE = ".gitattributes"
ATTRIBUTES = ("* -text", "log/*.jsonl merge=union")


def ensure_attributes(root: Path) -> list[str]:
    """Eksik nitelik satırlarını ekler (kullanıcı satırlarına dokunmaz, `merge=union` sonda kalır)."""
    ga = Path(root) / ATTRIBUTES_FILE
    cur = ga.read_text(encoding="utf-8").splitlines() if ga.exists() else []
    add = [x for x in ATTRIBUTES if x not in cur]
    if add:
        last = ATTRIBUTES[-1]
        kept = [ln for ln in cur if ln != last]
        tail = [x for x in add if x != last] + [last]
        body = "\n".join(kept).rstrip("\n")
        ga.write_text((body + "\n" if body else "") + "\n".join(tail) + "\n", encoding="utf-8", newline="\n")
    return add


# ---------------------------------------------------------------- cihaz kimliği
# Commit iletisi hangi cihazın yazdığını söyler (S-59). Kimlik rastgele DEĞİL, ana makine adının
# özetidir: aynı makinedeki bütün vault'lar aynı kimliği taşır. `BELLEK_CIHAZ` ile açık etiket verilebilir
# (ör. "masaustu"); sır değildir, ağa çıkmaz.
DEVICE_TRAILER = "Bellek-Cihaz"
_DEVICE: str | None = None


def device_id() -> str:
    """Commit damgasındaki cihaz kimliği (`cihaz.kimlik`): `BELLEK_CIHAZ` misafir etiketi > yerel kimlik
    (`~/.config/bellek/cihaz.json`, `c-xxxxxxxx`) > eski damga (makine adının sha256 öneki). Kimlik dosyası
    yoksa damga 0.77 ile birebir aynıdır. Süreç içinde önbelleklenir; `cihaz tanit` önbelleği boşaltır."""
    global _DEVICE
    if _DEVICE is None:
        from . import cihaz
        try:
            _DEVICE = cihaz.kimlik()["id"]
        except Exception:  # noqa: BLE001 — damga commit'i düşürmesin (D8): eski kurala dön
            _DEVICE = cihaz.misafir_etiketi() or cihaz.eski_ozet()
    return _DEVICE


def _signed(message: str) -> str:
    """İletiye cihaz damgasını ekler (zaten varsa dokunmaz)."""
    if DEVICE_TRAILER + ":" in message:
        return message
    return f"{message}\n\n{DEVICE_TRAILER}: {device_id()}"


def init(root: Path, now: str, trusted=()) -> dict:
    root = Path(root)
    if not available():
        raise RuntimeError("git kurulu değil")
    created = not is_repo(root)
    if created:
        r = _git(root, "init", "-q")
        if r.returncode != 0:
            raise RuntimeError(f"git init başarısız: {r.stderr.strip()}")
    added = ensure_ignores(root)
    attrs = ensure_attributes(root)
    res = commit(root, now, f"bellek: git takibi başladı ({now})" if created else f"bellek: git takibi ({now})",
                 trusted=trusted)
    return {"repo": str(root / ".git"), "created": created, "ignores_added": added,
            "attributes_added": attrs, **res}


def pending(root: Path) -> list[str]:
    """Commit edilmemiş yollar (porcelain); depo değilse boş. Git durumu okunamazsa RuntimeError:
    bozuk depo "temiz" sayılırsa hata sessizce yutulur (D8)."""
    if not is_repo(root):
        return []
    return [p for _, p in _porcelain(root)]



IMMUTABLE_DIRS = ("notes/",)


def _porcelain(root: Path) -> list[tuple[str, str]]:
    """`-z` biçimi: yol tırnaklanmaz/kaçışlanmaz (ASCII dışı ad `"\\303..."` olarak gelip eşleşmeden
    kaçmasın). Taşımada hem yeni hem eski yol döner."""
    r = _git(root, "status", "--porcelain", "-z", "--untracked-files=all")
    if r.returncode != 0:
        raise RuntimeError(f"git status: {(r.stderr or r.stdout).strip()[:200]}")
    out = []
    items = r.stdout.split("\0")
    i = 0
    while i < len(items):
        ent = items[i]
        i += 1
        if len(ent) < 4:
            continue
        xy = ent[:2]
        out.append((xy, ent[3:]))
        if set(xy) & set("RC") and i < len(items):
            out.append((xy, items[i]))
            i += 1
    return out


def tampered(root: Path) -> list[str]:
    """İzlenen bir authored kaydın değiştirilmesi/silinmesi/taşınması (D14). bellek notu hiç
    değiştirmez; git'te M/D/R görünen not dosyası kapının görmediği bir yoldan (Bash, editör)
    elle düzenlenmiştir. Yeni (izlenmeyen) not `unlogged` ile ayrıca denetlenir."""
    if not is_repo(root):
        return []
    return _tampered(_porcelain(root))


def _tampered(porc: list[tuple[str, str]]) -> list[str]:
    return list(dict.fromkeys(p for xy, p in porc if p.startswith(IMMUTABLE_DIRS) and set(xy) & set("MDR")))


def deleted_notes(root: Path) -> list[str]:
    """Çalışma ağacında SİLİNMİŞ görünen not yolları (D). `unut --tamamen` kendi sildiği dosyayı
    commit'e alırken kullanır; başka bir yol bu listeyi silme muafiyeti olarak kullanamaz (`commit`
    yalnız gerçekten D olan yolları kabul eder)."""
    if not is_repo(root):
        return []
    return list(dict.fromkeys(p for xy, p in _porcelain(root) if p.startswith(IMMUTABLE_DIRS) and "D" in xy))


def _new_notes(porc: list[tuple[str, str]]) -> list[str]:
    # İndeksin not saydığı yollar (index.note_paths ile aynı kural): notes/ altında, gizli parça yok, .md.
    return list(dict.fromkeys(
        p for xy, p in porc
        if p.startswith(IMMUTABLE_DIRS) and p.endswith(".md") and (xy == "??" or "A" in xy)
        and not any(part.startswith(".") for part in p.split("/")[1:])))


def _bekle(sn: float) -> None:
    """Motorun kendi kısa beklemeleri (taze dosya yeniden bakışı, index.lock yeniden denemesi). Testler YALNIZ bunu
    taklit eder: `time.sleep` modül niteliğidir, onu taklit etmek süreçteki her beklemeyi (ör. `subprocess`'in git
    çocuğunu biçmek için yük altında yaptığı kısa yoklamaları) da sayar ve test makine yüküne bağlı kırmızıya döner."""
    time.sleep(sn)


def unlogged(root: Path, porc: list[tuple[str, str]] | None = None) -> list[str]:
    """Yeni (izlenmeyen) not dosyalarından log karşılığı olmayan ya da özeti log'la tutmayanlar.
    Bash ile bırakılan sahte kayıt `tampered`'a görünmez (değişen değil, yeni dosyadır); burada yakalanır.
    Maliyet: yeni not başına bir özet + artımlı log okuması (index.sync_provenance)."""
    if not is_repo(root):
        return []
    from . import index
    news = _new_notes(_porcelain(root) if porc is None else porc)
    bad = index.unlogged_paths(root, news)
    if bad and _recent(root, bad):
        # Eşzamanlı bir yazım dosyayı koymuş, log satırını henüz eklememiş olabilir (ms penceresi):
        # meşru kayda "sahte" denmesin diye yalnız taze dosyalarda bir kez kısa bekleyip yeniden bakılır.
        _bekle(0.3)
        bad = index.unlogged_paths(root, list(bad))
    return sorted(bad)


def _recent(root: Path, rels, seconds: float = 5.0) -> bool:
    now = time.time()
    for rel in rels:
        try:
            if now - (Path(root) / rel).stat().st_mtime < seconds:
                return True
        except OSError:
            continue
    return False


def suspects(root: Path) -> tuple[list[str], list[str]]:
    """(elle değişen izlenen notlar, log karşılığı olmayan yeni notlar) — tek `git status` ile."""
    if not is_repo(root):
        return [], []
    porc = _porcelain(root)
    return _tampered(porc), unlogged(root, porc)


def all_suspects(root: Path) -> tuple[list[str], list[str], list[tuple[str, str]]]:
    """`suspects` + korumalı yapılandırma (`guarded`) — tek `git status` ile (Stop kancası)."""
    rep = stop_scan(root)
    return rep["modified"], rep["unlogged"], rep["guarded"]


def stop_scan(root: Path) -> dict:
    """Tur sonu taraması, tek `git status` ile: şüpheliler (commit dışı kalır, uyarılır), gevşemiş dışlama
    kuralları (`ignore_problems`, uyarılır), değişen pinned dosyaları (`pinned_changes`, yalnız bildirilir),
    gizli bilgi taşıyan dosyalar (`secret`) ve motor dışı commit'lerin açık şüphelileri (`history`)."""
    if not is_repo(root):
        return {"modified": [], "unlogged": [], "guarded": [], "secret": [], "ignored": [], "pinned": [],
                "history": []}
    hist = history_check(root)
    porc = _porcelain(root)
    return {**working_suspects(root, porc, hist=hist), "ignored": ignore_problems(root),
            "pinned": pinned_changes(root, porc), "history": hist}


# ---------------------------------------------------------------- pinned (bilerek düzenlenebilir)
# `pinned/**` her oturum kartına girer ve ajan onu bilerek günceller (Core, Threads, Last-Session): kapı
# engellemez, commit'e girer. Ama değişiklik görünür olmalıdır: Stop değişen dosyayı satır sayısıyla bildirir.
PINNED_DIR = "pinned/"


def pinned_changes(root: Path, porc: list[tuple[str, str]] | None = None) -> list[dict]:
    """Çalışma ağacında HEAD'den farklı pinned dosyaları: [{"path", "added", "deleted", "sha"}].
    `sha` içerik özetidir (silinmişse "-"): aynı içerik ikinci kez bildirilmesin diye. Maliyet: pinned
    değişmemişse sıfır ek süreç; değişmişse bir `git diff --numstat`."""
    if not is_repo(root):
        return []
    porc = _porcelain(root) if porc is None else porc
    items = {p: xy for xy, p in porc if p.startswith(PINNED_DIR)}
    if not items:
        return []
    nums: dict[str, tuple[int, int]] = {}
    r = _git(root, "diff", "--numstat", "--no-ext-diff", "--no-textconv", "--no-renames", "-z", "HEAD", "--",
             *[f":(literal){p}" for p in items])
    if r.returncode == 0:
        for ent in r.stdout.split("\0"):
            parts = ent.split("\t", 2)
            if len(parts) == 3:
                a, d = (int(x) if x.isdigit() else 0 for x in parts[:2])
                nums[parts[2]] = (a, d)
    out = []
    for p in sorted(items):
        path = Path(root) / p
        try:
            data = path.read_bytes() if path.is_file() else None
        except OSError:
            data = None
        if p not in nums:  # yeni (izlenmeyen) dosya ya da HEAD yok: satırların hepsi eklenmiştir
            nums[p] = (data.count(b"\n") + (1 if data and not data.endswith(b"\n") else 0) if data else 0, 0)
        out.append({"path": p, "added": nums[p][0], "deleted": nums[p][1],
                    "sha": hashlib.sha256(data).hexdigest()[:16] if data is not None else "-"})
    return out


# ---------------------------------------------------------------- dışlama kuralları
# Vault'un `.gitignore`'u (ya da `.git/info/exclude`, kullanıcının global dışlama dosyası) gevşerse ya da
# authored dizini kapsarsa tespit körleşir: yok sayılan yeni not `git status`'ta görünmez. Dosyanın kendisi
# korunmaz (kullanıcı meşru satır ekler); SONUÇ denetlenir: motorun izlemesi gereken yollar yok sayılıyor mu,
# yok sayması gereken (sır, türetilmiş) yollar izleniyor mu. Tek `git check-ignore` süreci.
MUST_TRACK = (
    "notes/2026/01/bellek-yoklama.md", "proposals/bellek-yoklama.md", "projects/bellek-yoklama.md",
    "log/2026-01-01.jsonl", "log/counters.jsonl", "log/counters-2026-01-01.jsonl",
    "policy.json", "bellek", ".bellek/motor/bellek/gate.py",
    "pinned/bellek-yoklama.md", "AGENTS.md", ".gitignore", ".gitattributes",
)
MUST_IGNORE = (".index/bellek-yoklama", ".locks/bellek-yoklama", ".bellek/serve-token")


def ignore_problems(root: Path) -> list[tuple[str, str]]:
    """[(yol, neden)]: izlenmesi gerekirken yok sayılan ya da yok sayılması gerekirken izlenen yollar."""
    if not is_repo(root):
        return []
    root = Path(root)
    # Kurulu olmayan hostun dosyası ve kullanılmayan sır yoklanmaz: kullanıcının `.codex/` gibi bir dizini
    # global dışlama dosyasında tutması kurulu olmayan bir host için her oturum uyarı doğurmasın.
    extra = [p for p in (*sorted(HOST_SET), *(f"{d}/{n}/SKILL.md" for d in ENGINE_SKILL_DIRS for n in ENGINE_SKILLS))
             if (root / p).exists()]
    must_ignore = [p for p in MUST_IGNORE if not p.endswith("serve-token") or (root / p).exists()]
    probes = (*MUST_TRACK, *extra, *must_ignore)
    r = _git_bytes(root, "check-ignore", "--no-index", "--stdin", "-z", data="\0".join(probes).encode("utf-8") + b"\0")
    if r.returncode not in (0, 1):
        return [(".gitignore", "ignore rules could not be read: " + r.stderr.decode("utf-8", "replace").strip()[:120])]
    hit = set(x for x in r.stdout.decode("utf-8", "replace").split("\0") if x)
    out = [(p, "is ignored: its changes are invisible, detection is blind") for p in probes if p in hit and p not in must_ignore]
    out += [(p, "is not ignored: it would be committed") for p in must_ignore if p not in hit]
    return out


def repo_exec_hazards(root: Path) -> list[str]:
    """Vault deposunda kullanıcının kendi `git` komutunda kod çalıştırabilecek yerel ayar/kanca (doctor).
    Motorun kendi çağrıları bunlardan etkilenmez (`SAFE_CFG`); `filter.*` bunun dışındadır (bkz. SAFE_CFG)."""
    root = Path(root)
    out = []
    hooks = root / ".git" / "hooks"
    try:
        for f in sorted(hooks.iterdir()) if hooks.is_dir() else []:
            if f.is_file() and not f.name.endswith(".sample") and os.access(f, os.X_OK):
                out.append(f".git/hooks/{f.name} (executable hook)")
    except OSError:
        pass
    r = _git(root, "config", "--local", "--name-only", "--get-regexp",
             r"^(core\.(hookspath|fsmonitor|sshcommand|pager|editor|askpass)|diff\.external"
             r"|(filter|diff|merge)\..*\.(clean|smudge|process|textconv|command|driver))$")
    if r.returncode == 0:
        out += [f"git config {k} (local; runs commands)" for k in dict.fromkeys(r.stdout.split())]
    return out


# ---------------------------------------------------------------- korumalı yapılandırma
# Kapı (PreToolUse) yalnız dosya araçlarını görür. Motorun güvendiği yapılandırma (politika, günlük,
# çalışan motor, kanca dosyaları, başlatıcı) Bash ile değişirse tur sonunda burada yakalanır; commit
# dışı kalır, Stop bir kez uyarır, doctor HATA verir. Ölçüt sınıfa göre:
#   - policy.json, `bellek` başlatıcı, .bellek/motor/**, host kanca dosyaları: motor bunları YALNIZ
#     init/setup/update/install komutlarıyla yazar; o komutlar kendi commit'ini `trusted` ile atar.
#     HEAD'den her fark (değişme, silme, taşıma; HEAD varken yeni dosya) şüphelidir.
#   - log/**: yalnız EKLENİR. HEAD içeriği çalışma ağacının öneki değilse kurcalamadır. Eklenen satırlar
#     ucuz tutarlılıktan geçer (JSON nesnesi, zorunlu alanlar, dosya tarihi, köken satırının özeti diskteki
#     notla tutar). Biçimce ve özetçe tutarlı sahte satır ayırt EDİLEMEZ (imza yok; bilinen sınır).
#   - .claude/settings.local.json: host'un kendisi de yazar (izin onayları); yalnız kanca anahtarları.
# `.gitignore` kapsamındakiler (`.index/`, `.locks/`) git'te görünmez; kapsam dışıdır.

POLICY_FILE = "policy.json"
LAUNCHER_FILE = "bellek"
# Vault kökü başlatıcısının motorca yazılmış standart içerikleri (güncel + eski sürümler). Çalışma ağacında
# bunlardan biriyle birebir aynı (ve POSIX'te çalıştırılabilir) başlatıcı kurcalama sayılmaz: içerik zararsızdır,
# ajan yazsa bile yalnız gömülü motoru çağırır. hosts/install.py başlatıcıyı buradan yazar (D11: tek kaynak).
_LAUNCHER_HEAD = "#!/bin/sh\n# bellek kısayolu: vault kökünden `./bellek <komut>` (gömülü motoru çağırır)\n"
_LAUNCHER_EXEC = 'exec python3 "$(dirname "$0")/.bellek/motor/bin/bellek" "$@"\n'
ROOT_LAUNCHER = (_LAUNCHER_HEAD
                 + "# Windows Git Bash/MSYS/Cygwin'de python3 yoktur (ya da Microsoft Store yer tutucusudur): "
                   "Python başlatıcısı `py -3`.\n"
                 + 'case "$(uname -s 2>/dev/null)" in\n'
                 + '  MINGW*|MSYS*|CYGWIN*) exec py -3 "$(dirname "$0")/.bellek/motor/bin/bellek" "$@" ;;\n'
                 + "esac\n" + _LAUNCHER_EXEC)
LAUNCHER_TEXTS = (ROOT_LAUNCHER, _LAUNCHER_HEAD + _LAUNCHER_EXEC)  # 0.55.0+, 0.54.x ve öncesi
MOTOR_DIR = ".bellek/motor/"
# S-134: kullanıcı cihaz parçalarını (belirteçler dahil) gizli kasada DÜZ tutmayı seçti; bu önek sır taramasından
# muaftır (commit, gelen commit incelemesi, push öncesi tarama). Kasanın geri kalanı eskisi gibi taranır; kasa yalnız
# private olduğu doğrulanmış uzağa gider.
SIR_SERBEST = ("cihaz-yedek/",)
LOG_DIR = "log/"
# bellek'in kurduğu host dosyaları; hosts/install.py buradan okur (çekirdek host import etmez, D11).
HOST_FILES = {
    "claude": (".claude/settings.json",),
    "codex": (".codex/hooks.json", ".codex/config.toml"),
    "opencode": (".opencode/plugins/bellek.js",),
    "hermes": (".hermes/plugins/bellek/__init__.py", ".hermes/plugins/bellek/plugin.yaml"),
    "agy": (".agents/hooks.json",),
}
# S-163: desteği kaldırılan hostların (Kiro, Pi, OMP) eski kanca dosyaları. Güncelleme bellek'in yazdığı kopyayı siler;
# silme motorun commit'ine girer ve dosya o zamana dek host dosyası gibi korunur.
KALDIRILAN_HOST_FILES = (".kiro/hooks/bellek.json", ".pi/extensions/bellek.ts", ".omp/hooks/pre/bellek.ts")
HOST_SET = frozenset((*(p for ps in HOST_FILES.values() for p in ps), *KALDIRILAN_HOST_FILES))
# Motorun kurduğu skill'ler (hosts/skills_builtin.SKILLS, SKILL_DIRS; test eşitliği denetler). Ajana
# talimattır: motor dışında değişirse korumalı yapılandırma gibi ele alınır. `bellek*` adı motora ayrılmıştır
# (skill.validate prosedür skill'ine bu adı vermez); kapıdaki `.claude/skills/bellek*/**` ile aynı kural.
ENGINE_SKILLS = ("bellek", "bellek-doktor", "bellek-devir")
KALDIRILAN_SKILLS = ("bellek-karar", "bellek-ses")  # güncelleme kurulu kopyayı siler; silme de motorun commit'ine girer
ENGINE_SKILL_DIRS = (".claude/skills", ".agents/skills", ".opencode/skills")
KALDIRILAN_SKILL_DIRS = (".kiro/skills",)  # S-163: Kiro desteği kalktı; güncelleme oradaki bellek skill'lerini siler
SKILL_WRITES = tuple(f"{d}/{n}/" for d in ENGINE_SKILL_DIRS for n in (*ENGINE_SKILLS, *KALDIRILAN_SKILLS)) + tuple(
    f"{d}/{n}/" for d in KALDIRILAN_SKILL_DIRS for n in (*ENGINE_SKILLS, *KALDIRILAN_SKILLS))
# Host'un kendisinin de yazdığı dosya: yalnız kancaları değiştiren anahtarlar izlenir.
HOST_KEY_FILES = {".claude/settings.local.json": ("hooks", "disableAllHooks")}
# Motor komutlarının kendi commit'lerinde güvendiği yollar (`trust_except` ile daraltılır).
ENGINE_WRITES = (POLICY_FILE, LAUNCHER_FILE, MOTOR_DIR, *sorted(HOST_SET), *HOST_KEY_FILES, *SKILL_WRITES)
_DATED_LOG = re.compile(r"log/(\d{4}-\d{2}-\d{2})\.jsonl")
_PROVENANCE_OPS = ("write", "import", "adopt")  # index.PROVENANCE_OPS


def guard_class(rel: str) -> str | None:
    if rel == POLICY_FILE:
        return "policy"
    if rel == LAUNCHER_FILE:
        return "launcher"
    if rel.startswith(MOTOR_DIR):
        return "motor"
    if rel in HOST_SET:
        return "host"
    if rel in HOST_KEY_FILES:
        return "host_keys"
    if rel.startswith(LOG_DIR):
        return "log"
    if _engine_skill(rel):
        return "skill"
    return None


def _engine_skill(rel: str) -> bool:
    for d in (*ENGINE_SKILL_DIRS, *KALDIRILAN_SKILL_DIRS):
        if rel.startswith(d + "/"):
            name = rel[len(d) + 1:].split("/", 1)
            return len(name) == 2 and name[0].startswith("bellek")
    return False


def _cat_batch(root: Path, specs: list[str], check: bool = False) -> dict[str, tuple[str, str, int, bytes | None]]:
    """TEK `git cat-file --batch[-check]`: {spec: (oid, tür, boyut, içerik|None)}; olmayan nesne sonuçta yoktur.
    Satır sonu içeren yol okunamaz (çağıran fail-closed davranır)."""
    specs = list(dict.fromkeys(s for s in specs if "\n" not in s))
    if not specs:
        return {}
    r = _git_bytes(root, "cat-file", "--batch-check" if check else "--batch",
                   data="".join(s + "\n" for s in specs).encode("utf-8"))
    if r.returncode != 0:
        raise RuntimeError(f"git cat-file: {r.stderr.decode('utf-8', 'replace').strip()[:200]}")
    out, buf, i = {}, r.stdout, 0
    for s in specs:
        j = buf.find(b"\n", i)
        if j < 0:
            break
        head, i = buf[i:j].split(), j + 1
        if not head or head[-1] in (b"missing", b"ambiguous") or len(head) != 3 or not head[2].isdigit():
            continue
        size, data = int(head[2]), None
        if not check:
            data, i = buf[i:i + size], i + size + 1
        out[s] = (head[0].decode(), head[1].decode(), size, data)
    return out


class _GuardCtx:
    """Tek denetimin tembel git bilgileri. `base`: karşılaştırma tabanı (çalışma ağacında HEAD; motor dışı
    commit incelemesinde son güvenilen commit). `rev`: içeriğin okunduğu commit (None: çalışma ağacı)."""

    def __init__(self, root: Path, items: dict[str, str], base: str = "HEAD", rev: str | None = None):
        self.root = Path(root)
        self._items = items
        self.base, self.rev = base, rev
        self.strict = False  # True: sonu `\n`siz günlük satırı şüpheli (commit'e girecek içerik, B-2)
        self._has_head: bool | None = None
        self._heads: dict[str, tuple[str, int]] | None = None
        self._blobs: dict[str, tuple[str, str, int, bytes | None]] = {}

    def has_head(self) -> bool:
        if self._has_head is None:
            self._has_head = _git(self.root, "rev-parse", "-q", "--verify", self.base).returncode == 0
        return self._has_head

    def log_head(self, rel: str) -> tuple[str, int] | None:
        if self._heads is None:
            # Değişmiş görünen bütün günlükler için TEK `git cat-file --batch-check` (içerik aktarılmaz).
            want = [p for p, xy in self._items.items() if guard_class(p) == "log" and "M" in xy and "\n" not in p]
            self._heads = {}
            if want:
                try:
                    got = _cat_batch(self.root, [f"{self.base}:{p}" for p in want], check=True)
                except RuntimeError:
                    got = {}
                for p in want:
                    hit = got.get(f"{self.base}:{p}")
                    if hit and hit[1] == "blob":
                        self._heads[p] = (hit[0], hit[2])
        return self._heads.get(rel)

    def head_json(self, rel: str) -> dict:
        r = _git(self.root, "show", f"{self.base}:{rel}")
        if r.returncode != 0:
            return {}
        try:
            v = json.loads(r.stdout)
        except ValueError:
            return {}
        return v if isinstance(v, dict) else {}

    def prefetch(self, rels: list[str]) -> None:
        """`rev` kipinde verilen yolların içeriği tek süreçle önbelleğe alınır."""
        if self.rev:
            self._blobs.update(_cat_batch(self.root, [f"{self.rev}:{p}" for p in rels if f"{self.rev}:{p}" not in self._blobs]))

    def sizes(self, rels: list[str]) -> dict[str, int]:
        """Okunacak içeriklerin boyutu (yok/normal dosya değilse sonuçta yoktur; sembolik bağ -1: içeriği
        izlenmez, yalnız adı denetlenir). `rev` kipinde tek `git cat-file --batch-check`."""
        if self.rev:
            got = _cat_batch(self.root, [f"{self.rev}:{p}" for p in rels], check=True)
            return {p: got[f"{self.rev}:{p}"][2] for p in rels
                    if f"{self.rev}:{p}" in got and got[f"{self.rev}:{p}"][1] == "blob"}
        out = {}
        for p in rels:
            s = self._disk_size(p)
            if s is not None:
                out[p] = s
        return out

    def _disk_size(self, rel: str) -> int | None:
        p = self.root / rel
        try:
            if p.is_symlink():
                return -1
            st = p.stat()
        except OSError:
            return None
        return st.st_size if p.is_file() else None

    def read(self, rel: str) -> bytes:
        if not self.rev:
            return (self.root / rel).read_bytes()
        key = f"{self.rev}:{rel}"
        if key not in self._blobs:
            self.prefetch([rel])
        hit = self._blobs.get(key)
        if not hit or hit[3] is None:
            raise OSError(f"{key} okunamadı")
        return hit[3]

    def base_blobs(self, rels: list[str]) -> dict[str, bytes]:
        got = _cat_batch(self.root, [f"{self.base}:{p}" for p in rels]) if rels else {}
        return {p: got[f"{self.base}:{p}"][3] for p in rels if f"{self.base}:{p}" in got}


def _items(porc: list[tuple[str, str]]) -> dict[str, str]:
    items: dict[str, str] = {}
    for xy, p in porc:
        items.setdefault(p, xy)
    return items


def guarded(root: Path, porc: list[tuple[str, str]] | None = None, base: str = "HEAD", rev: str | None = None,
            ctx: "_GuardCtx | None" = None) -> list[tuple[str, str]]:
    """Korumalı yapılandırma yollarından motor komutu dışında değişmiş görünenler: [(yol, neden)].
    `base`/`rev`: motor dışı commit incelemesinde taban ve içeriğin okunduğu commit (varsayılan: HEAD ve
    çalışma ağacı). Maliyet: değişmiş korumalı yol yoksa sıfır ek süreç; değişmiş günlük varsa bir
    `git cat-file` + taban boyutu kadar baytın özeti."""
    if not is_repo(root):
        return []
    porc = _porcelain(root) if porc is None else porc
    items = {p: xy for p, xy in _items(porc).items() if guard_class(p)}
    if not items:
        return []
    ctx = ctx or _GuardCtx(root, items, base, rev)
    out = []
    for p, xy in items.items():
        why = _guard_reason(ctx, p, xy)
        if why:
            out.append((p, why))
    return sorted(out)


def _guard_reason(ctx: _GuardCtx, p: str, xy: str) -> str | None:
    cls = guard_class(p)
    new = xy == "??" or ("A" in xy and "D" not in xy)
    if new and not ctx.has_head():
        return None  # henüz commit yok: karşılaştırılacak taban yok (ilk commit hepsini alır)
    if cls == "host_keys":
        return _keys_reason(ctx, p, deleted="D" in xy)
    if "D" in xy:
        return "deleted"
    if "R" in xy:
        return "moved"
    if "T" in xy:
        return "file type changed"
    if cls == "log":
        return _log_reason(ctx, p, new)
    if cls == "launcher" and ctx.rev is None and _canonical_launcher(ctx.root / p):
        return None
    return "created outside a bellek command" if new else "changed outside a bellek command"


def _canonical_launcher(path: Path) -> bool:
    try:
        if path.is_symlink() or not path.is_file():
            return False
        if os.name != "nt" and not path.stat().st_mode & 0o111:
            return False
        return path.read_bytes().decode("utf-8") in LAUNCHER_TEXTS
    except (OSError, UnicodeDecodeError):
        return False


def _keys_reason(ctx: _GuardCtx, p: str, deleted: bool) -> str | None:
    head = ctx.head_json(p)
    try:
        cur = {} if deleted else json.loads(ctx.read(p).decode("utf-8"))
    except (OSError, ValueError):
        return "unreadable; hook keys could not be checked"
    if not isinstance(cur, dict):
        return "not a JSON object; hook keys could not be checked"
    changed = [k for k in HOST_KEY_FILES[p] if head.get(k) != cur.get(k)]
    return f"hook key changed: {', '.join(changed)}" if changed else None


def _blob_id(data: bytes, oid_len: int) -> str:
    h = hashlib.sha256() if oid_len == 64 else hashlib.sha1()
    h.update(b"blob %d\0" % len(data))
    h.update(data)
    return h.hexdigest()


def _log_reason(ctx: _GuardCtx, p: str, new: bool) -> str | None:
    if not p.endswith(".jsonl"):
        return "file in the log directory that the engine did not write"
    if not ctx.rev and (ctx.root / p).is_symlink():
        return "log file is a symlink"
    try:
        data = ctx.read(p)
    except OSError:
        return "unreadable"
    if new:
        return _tail_reason(ctx, p, data)
    head = ctx.log_head(p)
    if head is None:
        return "base version unreadable; append-only check not possible"
    oid, size = head
    if len(data) >= size and _blob_id(data[:size], len(oid)) == oid:
        return _tail_reason(ctx, p, data[size:])
    if not ctx.rev:
        return "append-only: committed lines were deleted or changed"
    # GEÇMİŞTE birleşim (union) ile gelen günlük: başka cihazın satırları araya girmiş olabilir, bu yüzden
    # önek tutmaz. Ölçüt aynı güvenceyi korur: TABANDAKİ HER SATIR (çoklukla) DURMALI; yeni satırlar
    # çalışma ağacındaki gibi tek tek doğrulanır. Çalışma ağacında bu gevşetme YOKTUR (orada önek şart).
    try:
        base_data = ctx.base_blobs([p]).get(p, b"")
    except (OSError, RuntimeError):
        return "base version unreadable; append-only check not possible"
    extra = _extra_lines(base_data, data)
    if extra is None:
        return "append-only: committed lines were deleted or changed"
    return _tail_reason(ctx, p, extra)


def _line_counts(data: bytes) -> dict[bytes, int]:
    out: dict[bytes, int] = {}
    for line in data.splitlines():
        out[line] = out.get(line, 0) + 1
    return out


def _extra_lines(base: bytes, data: bytes) -> bytes | None:
    """`data` tabandaki bütün satırları (çoklukla) taşıyorsa YALNIZ yeni satırları döndürür; satır
    kaybolmuş/değişmişse None (birleşim yalnız ekler, silmez). Boş satırlar da sayılır."""
    want = _line_counts(base)
    have = _line_counts(data)
    for line, n in want.items():
        if have.get(line, 0) < n:
            return None
    extra = []
    seen: dict[bytes, int] = {}
    for line in data.splitlines():
        seen[line] = seen.get(line, 0) + 1
        if seen[line] > want.get(line, 0):
            extra.append(line)
    return b"".join(line + b"\n" for line in extra)


def _tail_reason(ctx: _GuardCtx, p: str, tail: bytes) -> str | None:
    end = tail.rfind(b"\n") + 1
    if tail[end:].strip() and (ctx.strict or ctx.rev):
        # Sonu `\n` ile bitmeyen satır denetlenemez; commit'e girerse HEAD önekine dönüp bir daha hiç denetlenmezdi
        # (S-74 B-2). Yalnız commit'e girecek içerikte (strict) şüpheli; salt `guarded` çağrısında eşzamanlı yazım
        # ortasındaki satır tolere edilir.
        return "appended data ends without a newline (unchecked last line)"
    m = _DATED_LOG.fullmatch(p)
    sayac = audit.SAYAC_ADI.fullmatch(p.removeprefix(LOG_DIR))
    for n, line in enumerate(tail[:end].splitlines(), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return f"appended line {n} is not JSON"
        if not isinstance(row, dict):
            return f"appended line {n} is not a JSON object"
        if m:
            why = _dated_row_problem(ctx, row, m.group(1))
        elif sayac or p == LOG_DIR + audit.ESKI_SAYAC:
            why = _counter_row_problem(row, sayac.group(1) if sayac else None)
        else:
            why = None
        if why:
            return f"appended line {n}: {why}"
    return None


def _dated_row_problem(ctx: _GuardCtx, row: dict, date: str) -> str | None:
    miss = [k for k in audit.LOG_REQUIRED if row.get(k) in (None, "")]
    if miss:
        return f"required field missing {miss}"
    ts = row.get("ts")
    if not isinstance(ts, str) or ts[:10] != date:
        return "timestamp does not match the file date"
    path, want = row.get("path"), row.get("file_sha256")
    # Not değişmez ve satırdan ÖNCE yazılır: motorun eklediği köken satırının özeti diskteki notla her
    # zaman tutar (zamanlamadan bağımsız). Tutmayan satır var olan bir notun kökenini ele geçirme ya da
    # meşru notu karantinaya düşürme denemesidir. Özeti doğru sahte satır buradan ayırt edilemez (sınır).
    if row.get("op") in _PROVENANCE_OPS and isinstance(path, str) and path.startswith("notes/") \
            and isinstance(want, str) and want not in ("", "-"):
        shown = json.dumps(path, ensure_ascii=False)
        try:
            got = hashlib.sha256(ctx.read(path)).hexdigest()
        except OSError:
            return f"the note named by the provenance line is missing ({shown})"
        if got != want:
            return f"the provenance line hash does not match the note on disk ({shown})"
    return None


def _counter_row_problem(row: dict, date: str | None = None) -> str | None:
    v = row.get("value")
    if not isinstance(row.get("ts"), str) or not isinstance(row.get("name"), str) \
            or isinstance(v, bool) or not isinstance(v, (int, float)):
        return "counter line format is broken"
    if date is not None and row["ts"][:10] != date:
        return "timestamp does not match the file date"
    return None


# ---------------------------------------------------------------- gizli bilgi (commit içeriği)
# Kurallar ve gerekçe: filescan.py. Burada yalnız git tarafı: hangi yol yeni/değişmiş, taban sürümü ne.

def secret_suspects(root: Path, porc: list[tuple[str, str]] | None = None, base: str = "HEAD",
                    rev: str | None = None, skip=(), ctx: "_GuardCtx | None" = None) -> list[tuple[str, str]]:
    """Commit'e girecek yeni/değişmiş dosyalardan gizli bilgi taşıyan ya da taranamayanlar: [(yol, neden)].
    Neden desen adını/kuralı verir, değeri asla. `skip`: zaten şüpheli ya da motor komutunun kendi yazdığı yollar
    (dizin için `/` ile biten önek). Maliyet: değişmiş dosya yoksa sıfır; varsa dosya okuma + değişmiş (günlük
    dışı) dosyaların taban sürümü için tek `git cat-file --batch` (günlükte taban boyutu `guarded` ile ortaktır)."""
    if not is_repo(root):
        return []
    porc = _porcelain(root) if porc is None else porc
    ctx = ctx or _GuardCtx(root, _items(porc), base, rev)
    cand: dict[str, bool] = {}
    serbest = (Path(root) / ".bellek-vault").is_file()  # S-134: muafiyet yalnız bellek kasasında
    for xy, p in porc:
        if p in cand or p.endswith("/") or set(xy) <= set("D ") or _is_trusted(p, skip) \
                or (serbest and _is_trusted(p, SIR_SERBEST)):
            continue
        cand[p] = xy == "??" or bool(set(xy) & set("ARC"))
    if not cand:
        return []
    sizes = ctx.sizes(list(cand))
    logs = {p for p, new in cand.items() if not new and guard_class(p) == "log"}
    small = [p for p, s in sizes.items() if 0 <= s <= filescan.MAX_BYTES]
    ctx.prefetch([p for p in sizes if p in logs or p in small])
    bases = ctx.base_blobs([p for p in small if not cand[p] and p not in logs])
    out = []
    for p, new in cand.items():
        why = _secret_reason(ctx, p, new, sizes.get(p), bases, p in logs)
        if why:
            out.append((p, why))
    return sorted(out)


def _secret_reason(ctx: _GuardCtx, p: str, new: bool, size: int | None, bases: dict, log: bool) -> str | None:
    if size is None:
        # Silinmiş, dizin ya da gömülü depo: commit'e girecek dosya içeriği yok. Commit'teki satır sonu içeren
        # yol `git cat-file`'a verilemez: taranamadı sayılır (fail-closed).
        return f"unreadable; {filescan.UNSCANNED}" if ctx.rev and "\n" in p else None
    if size < 0 or (new and filescan.dangerous_name(p)):
        return filescan.reason(p, b"", new=True)  # sembolik bağın hedefi izlenmez; ad kuralı yine geçerli
    start = 0
    if log:
        head = ctx.log_head(p)
        start = head[1] if head and head[1] <= size else 0
    if size - start > filescan.MAX_BYTES:
        return filescan.oversize(size - start)
    try:
        data = ctx.read(p)
    except OSError:
        return f"unreadable; {filescan.UNSCANNED}"
    if log:
        return filescan.reason(p, data[start:], new=False, tail=True)
    return filescan.reason(p, data, new=new, base=None if new else bases.get(p))


def working_suspects(root: Path, porc: list[tuple[str, str]] | None = None, trusted=(),
                     hist: list[dict] | None = None, deleted=(), restored=()) -> dict:
    """Çalışma ağacında commit dışı kalacaklar (HEAD'e göre): elle değişen notlar, log karşılığı olmayan yeni
    notlar, korumalı yapılandırma, gizli bilgi. `trusted`: motor komutunun kendi yazdığı yollar. `hist`: açık
    motor dışı commit şüphelileri; o yolu güvenilen tabandaki içeriğe GERİ getiren değişiklik şüpheli değildir
    (`git checkout <taban> -- <yol>` commit'e girebilsin). `deleted`: yalnız `unut --tamamen` komutunun
    sildiği, forget tombstone'u bulunan notlar: D14 silme alarmından muaftır (S-58). `restored`: yalnız
    `commit --geri-al`ın köken sürümüne döndürdüğü notlar; içerik HEAD günlüğündeki köken satırıyla tutmuyorsa
    muafiyet yoktur (S-140)."""
    porc = _porcelain(root) if porc is None else porc
    ctx = _GuardCtx(root, _items(porc))
    ctx.strict = True  # commit'e girecek içerik: yarım satır denetimden kaçıp tabana dönüşemez
    allowed = set(deleted)
    mod, new = [p for p in _tampered(porc) if p not in allowed], unlogged(root, porc)
    if restored:
        mod = [p for p in mod if not (p in restored and note_certified(root, p))]
    guard = [(p, why) for p, why in guarded(root, porc, ctx=ctx) if not _is_trusted(p, trusted)]
    if hist:
        mod = [p for p in mod if not _restored(root, p, hist)]
        guard = [(p, why) for p, why in guard if not _restored(root, p, hist)]
    flagged = (*mod, *new, *(p for p, _ in guard))
    sec = secret_suspects(root, porc, skip=(*trusted, *flagged), ctx=ctx)
    return {"modified": mod, "unlogged": new, "guarded": guard, "secret": sec}


def _restored(root: Path, rel: str, hist: list[dict]) -> bool:
    """Çalışma ağacındaki `rel`, onu kurcalayan motor dışı commit'in tabanındaki içerikle aynı mı (yoksa ikisinde de yok mu)."""
    for e in hist:
        if e.get("path") != rel or e.get("kind") == "taban":
            continue
        r = _git(root, "rev-parse", "-q", "--verify", f"{e['base']}:{rel}")
        want = r.stdout.strip() if r.returncode == 0 else None
        p = Path(root) / rel
        try:
            have = _blob_id(p.read_bytes(), len(want) if want else 40) if p.is_file() and not p.is_symlink() else None
        except OSError:
            continue
        if have == want:
            return True
    return False


def guarded_paths(root: Path) -> list[str]:
    """Komuttan ÖNCEKİ şüpheli korumalı yollar (`trust_except` için). Git okunamazsa boş değil
    hepsi: hiçbir şeye güvenilmez (fail-closed)."""
    try:
        return [p for p, _ in guarded(root)]
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return list(ENGINE_WRITES)


def trust_except(candidates, pre: list[str]) -> list[str]:
    """Motor komutunun yazdığı yollardan, komuttan önce ZATEN şüpheli olmayanlar. Birleştirerek yazan
    komut (ayar dosyasına kendi girdisini ekleyen install, politikaya eksikleri ekleyen update) önceki
    kurcalamayı kendi commit'iyle aklamasın."""
    out = []
    for t in candidates:
        if t.endswith("/"):
            ok = not any(p.startswith(t) for p in pre)
        else:
            ok = t not in pre
        if ok:
            out.append(t)
    return out


def _is_trusted(p: str, trusted) -> bool:
    return any(p == t or (t.endswith("/") and p.startswith(t)) for t in trusted)


def _unstage(root: Path, porc: list[tuple[str, str]], bad: list[str]) -> None:
    """Dışlanan yol sahnelenmişse (`git add` elle yapılmış) dışlama pathspec'i onu commit'ten
    çıkarmaz; önce index'ten indirilir."""
    badset = set(bad)
    staged = list(dict.fromkeys(p for xy, p in porc if p in badset and xy[0] not in " ?"))
    if staged:
        r = _git(root, "reset", "-q", "--", *[f":(literal){p}" for p in staged])
        if r.returncode != 0:
            raise RuntimeError(f"git reset: {(r.stderr or r.stdout).strip()[:200]}")


def commit(root: Path, now: str, message: str, trusted=(), seed: bool = True, deleted=(), restored=()) -> dict:
    """`git add -A` + commit. Değişiklik yoksa no-op. Hata işi durdurmaz; sayılır.

    `trusted`: motor komutunun KENDİ yazdığı korumalı yapılandırma yolları (dizin için `/` ile biten
    önek). Yalnız bunlar korumalı-yol denetiminden muaf tutulur; notlar hiçbir zaman muaf değildir.
    `deleted`: `unut --tamamen` komutunun sildiği notlar; yalnız çalışma ağacında gerçekten D görünen
    yollar kabul edilir (S-58).
    `restored`: `commit --geri-al`ın köken sürümüne döndürdüğü notlar (S-140); yalnız içerik HEAD günlüğündeki
    köken satırıyla tutuyorsa commit'e girer.
    `seed=False`: güvenilen taban kaydı YOKSA bu commit onu oluşturmaz (var olan kayıt olağan biçimde ilerler);
    bkz. `_sync_locked`."""
    root = Path(root)
    if not is_repo(root) or os.environ.get("BELLEK_NO_GIT") == "1":
        return {"committed": False, "reason": "disabled"}
    from .locking import LockTimeout, WaitLock
    if _git_salt_okunur(root):
        return _salt_okunur_ertele(root, now)
    try:
        # Bellek'in kendi commit'leri sıraya girer (Stop + CLI yazımı aynı anda): iki commit HEAD'i
        # aynı anda güncellerse "cannot lock ref" ile biri düşüyordu. Yeniden deneme yalnız
        # dışarıdan (kullanıcının kendi git'i) tutulan index.lock içindir. Bütçe varsa (kanca) kilit en çok
        # yazma payı dışında kalan süre kadar beklenir.
        with WaitLock(root / ".locks" / "git.lock", timeout=_lock_wait()):
            return _commit_locked(root, now, message, tuple(trusted), seed, tuple(deleted), tuple(restored))
    except (Deferred, LockTimeout) as e:
        audit.count(root, now, "commit_deferred", reason=type(e).__name__)
        return {"committed": False, "reason": "deferred"}
    except (OSError, subprocess.SubprocessError, RuntimeError) as e:
        if _EROFS in str(e) or getattr(e, "errno", None) == errno.EROFS:
            return _salt_okunur_ertele(root, now)
        print(f"bellek: git commit başarısız: {e}", file=sys.stderr)
        audit.count(root, now, "git_fail", error=type(e).__name__, neden=_fail_reason(e))
        return {"committed": False, "reason": f"error:{type(e).__name__}"}


# Ajan sandbox'ı (agy başsız/print kipi terminal sandbox'ı) `.git`'i salt okunur bağlar: CLI yazımı notu yazar
# ama commit "Read-only file system" ile düşer. Değişiklik çalışma ağacında kalır, sandbox dışındaki ilk commit
# (tur sonu kancası, senkron) onu işler; bu hata değil ertelemedir, `git_fail` sayılmaz (kasadaki 21 olayın 21'i).
# git `LC_ALL=C` ile çalışır (`_env`), ileti dile göre değişmez.
_EROFS = "Read-only file system"


def _git_salt_okunur(root: Path) -> bool:
    """`.git` dizini salt okunur bağlanmış mı (mount bayrağı; izin hatası değil). Bilinemiyorsa False."""
    g = Path(root) / ".git"
    if not hasattr(os, "statvfs") or not g.is_dir():
        return False
    try:
        return bool(os.statvfs(g).f_flag & os.ST_RDONLY)
    except (OSError, AttributeError):
        return False


def _salt_okunur_ertele(root: Path, now: str) -> dict:
    print("bellek: .git salt okunur (sandbox); commit ertelendi, değişiklik tur sonunda işlenir", file=sys.stderr)
    audit.count(root, now, "commit_deferred", reason="git_salt_okunur")
    return {"committed": False, "reason": "deferred"}


def _fail_reason(e: BaseException) -> str:
    """Sayaca yazılacak kısa neden: ilk satır, 160 karakter, ev dizini `~` (sayaç kasayla eşitlenir; yalnız tür
    yazılınca "RuntimeError" sayılarından hangi git hatası olduğu anlaşılmıyordu)."""
    msg = (str(e).strip().splitlines() or [""])[0][:160]
    try:
        home = str(Path.home())
    except (OSError, RuntimeError):
        home = ""
    return msg.replace(home, "~") if home and home != "/" else msg


def _lock_wait() -> float | None:
    left = remaining()
    return None if left is None else max(0.0, left - _write_reserve())


def _commit_locked(root: Path, now: str, message: str, trusted: tuple = (), seed: bool = True,
                   deleted: tuple = (), restored: tuple = ()) -> dict:
    # Önce motor dışı commit'ler (taban..HEAD) incelenir: kayıt kalıcıdır, bu commit tabanı aklamaz.
    st = _sync_locked(root, seed)
    porc = _porcelain(root)
    if not porc:
        return {"committed": False, "reason": "clean"}
    # Elle değiştirilmiş authored kayıt tarihe İŞLENMEZ: git'teki sürüm doğru olandır ve
    # `git checkout -- <yol>` ile geri gelir. Sayım ve uyarı Stop kancasında, oturum başına bir kez
    # (burada sayılsa her commit yeni sayaç satırı, yani yeni commit doğururdu).
    # Log karşılığı olmayan yeni not da işlenmez: indekslenmeyen sahte kayıt tarihe "meşru" girmesin.
    # Korumalı yapılandırma (politika, günlük, motor, kancalar) da motor komutu dışında değiştiyse işlenmez.
    # Gizli bilgi taşıyan (ya da taranamayan) yeni/değişmiş dosya da işlenmez (filescan).
    # `deleted`: yalnız `unut --tamamen`in sildiği VE çalışma ağacında gerçekten D görünen
    # notlar D14 silme alarmından muaftır; değiştirilmiş (M) bir not asla muaf değildir.
    gone = {p for xy, p in porc if p.startswith(IMMUTABLE_DIRS) and "D" in xy}
    deleted = tuple(p for p in dict.fromkeys(deleted) if p in gone)
    sus = working_suspects(root, porc, trusted, st.get("open"), deleted, restored)
    mod, new, guard, sec = sus["modified"], sus["unlogged"], sus["guarded"], sus["secret"]
    bad = mod + new + [p for p, _ in guard] + [p for p, _ in sec]
    extra = {**({"tampered": mod} if mod else {}), **({"unlogged": new} if new else {}),
             **({"guarded": guard} if guard else {}), **({"secret": sec} if sec else {})}
    badset = set(bad)
    if bad and all(p in badset for _, p in porc):
        return {"committed": False, "reason": "tampered_only", **extra}
    # Dallı modda uydu, yöneticinin ürettiği görünümleri commit etmez (S-128): yerelde kalır, bulgu değildir.
    held = [p for _, p in porc if p not in badset and uydu_tutar(p)] if uydu_dalli(root) else []
    if held:
        extra["held"] = held
        if all(p in badset or p in held for _, p in porc):
            return {"committed": False, "reason": "held_only", **extra}
    _need(_write_reserve())  # yazan adımlar başlamadan: yetmeyecekse depo hiç değişmeden ertelenir
    _unstage(root, porc, bad + held)
    spec = ["--", ".", *[f":(exclude,literal){p}" for p in bad + held]]
    for attempt in range(3):
        r = _git(root, "add", "-A", *spec)
        if r.returncode == 0:
            r = _git(root, "commit", "-q", "--no-gpg-sign", "-m", _signed(message), ident=True)
        # Kullanıcının kendi git işlemi index.lock tutuyorsa kısa bekle, yeniden dene (bütçe yettikçe).
        if r.returncode == 0 or "index.lock" not in (r.stderr or ""):
            break
        left = remaining()
        if left is not None and left < 0.2 * (attempt + 1) + _write_reserve():
            break
        _bekle(0.2 * (attempt + 1))
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[:200])
    head = _advance(root, st)
    # Başarı sayılmaz: sayaç satırı ağacı yeniden kirletirdi; başarının kaydı `git log`'dur.
    return {"committed": True, "commit": head, **extra}


# ---------------------------------------------------------------- motor dışı commit'ler (güvenilen taban)
# Tespit HEAD'e göre farka bakar; ajan Bash ile kendi `git add -A && git commit`'ini atarsa kurcalanmış
# yapılandırma, sahte not ya da gizli bilgi HEAD'e girer ve sonraki her denetim onu "taban" sayardı. Motor
# son gördüğü/attığı commit'i git'in izlemediği `.index/git-taban.json`'da tutar. HEAD ondan farklıysa aradaki
# commit'ler (motor dışı: kullanıcı, ajan, eşitleme) O TABANA göre aynı denetimlerden geçer (`_inspect`).
# Bulunan şüpheli kalıcı bir "açık" kayıttır: geçmiş YENİDEN YAZILMAZ; Stop oturumda bir kez uyarır, doctor
# HATA verir, yolun güvenilen tabanı ilerlemez. Açık kayıt kapanır: içerik tabana göre artık şüpheli değilse
# (`git revert`, `git checkout <taban> -- <yol>`), gizli bilgide ayrıca commit geçmişten çıkmışsa; ya da
# kullanıcı terminalden `bellek commit --onayla <yol>` derse. Taban HEAD'in atası değilse (rebase, reset,
# --amend) ortak ataya göre denetlenir ve bir kez "taban" kaydı açılır (`--onayla taban`); motor kilitlenmez.
# Kayıt yoksa (ilk kurulum, `.index` silinmiş) taban = HEAD: geriye dönük suçlama yok (bilinen sınır: silinen
# kayıtla birlikte incelenmemiş commit'ler ve açık kayıtlar da kaybolur).
STATE_FILE = ".index/git-taban.json"
TABAN = "taban"
UNSEEDED = "_kayitsiz"  # bellekte: kayıt yoktu ve bu commit onu oluşturmayacak (diske yazılmaz)
_OID = re.compile(r"[0-9a-f]{40}([0-9a-f]{24})?")


def _load_state(root: Path) -> dict:
    try:
        v = json.loads((Path(root) / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(v, dict) or not isinstance(v.get("head"), str) or not _OID.fullmatch(v["head"]):
        return {}
    opens = v.get("open") if isinstance(v.get("open"), list) else []
    v["open"] = [e for e in opens if isinstance(e, dict) and all(isinstance(e.get(k), str) for k in
                                                                 ("kind", "path", "reason", "base", "commit"))]
    rem = v.get("remotes") if isinstance(v.get("remotes"), dict) else {}
    v["remotes"] = {k: s for k, s in rem.items() if isinstance(k, str) and isinstance(s, str) and _OID.fullmatch(s)}
    return v


def _save_state(root: Path, st: dict) -> None:
    p = Path(root) / STATE_FILE
    try:
        p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)  # `.index` (yalnız yeni dizinin izni)
        body = {"head": st["head"], "open": st.get("open") or []}
        if st.get("remotes"):
            body["remotes"] = st["remotes"]  # senkronla bütünleşen uzak uçlar (yalnız bilgi)
        tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8", newline="")
        os.replace(tmp, p)
    except OSError as e:  # kayıt yazılamazsa taban ilerlemez: sonraki denetim aynı commit'leri yeniden inceler
        print(f"bellek: git tabanı kaydedilemedi: {e}", file=sys.stderr)


def _head(root: Path) -> str | None:
    r = _git(root, "rev-parse", "-q", "--verify", "HEAD^{commit}")
    return r.stdout.strip() if r.returncode == 0 and _OID.fullmatch(r.stdout.strip()) else None


def _is_ancestor(root: Path, a: str, b: str) -> bool:
    return _git(root, "merge-base", "--is-ancestor", a, b).returncode == 0


def history_check(root: Path) -> list[dict]:
    """Motor dışı commit'lerin bıraktığı açık şüpheliler (Stop, doctor): [{kind, path, reason, base, commit}].
    Olağan durumda (HEAD son bilinen commit, açık kayıt yok) maliyet bir dosya okuma + bir `git rev-parse`;
    değilse git kilidi altında aradaki commit'ler incelenir. Git okunamazsa taban ilerlemez, bilinenler döner."""
    if not is_repo(root):
        return []
    st = _load_state(root)
    if st and not st["open"] and st["head"] == _head(root):
        return []
    from .locking import WaitLock
    try:
        with WaitLock(Path(root) / ".locks" / "git.lock", timeout=_lock_wait()):
            return _sync_locked(root)["open"]
    except (OSError, subprocess.SubprocessError, RuntimeError) as e:
        print(f"bellek: motor dışı commit denetimi başarısız: {e}", file=sys.stderr)
        return st.get("open") or []


def trusted_base(root: Path) -> str | None:
    """Güvenilen taban: açık şüpheli varsa en eskisinin tabanı (ilerlemez), yoksa motorun son gördüğü commit."""
    st = _load_state(root)
    opens = [e for e in st.get("open") or [] if e["kind"] != TABAN]
    return opens[0]["base"] if opens else st.get("head")


def _sync_locked(root: Path, seed: bool = True) -> dict:
    """git kilidi altında: kayıt yoksa tabanı HEAD yapar; HEAD ilerlediyse aradakini inceler; açıkları yeniden dener.

    `seed=False` (yalnız `install --refresh`): kayıt yoksa OLUŞTURULMAZ ve commit'ten sonra da yazılmaz
    (`UNSEEDED`). Taban kaydını bilmeyen eski bir motorun `update`'i tazelemeyi YENİ motorla alt süreçte
    çalıştırır, motor değişikliğini ise sonra KENDİ commit'iyle işler; kayıt tazelemede doğsaydı o meşru
    commit "motor dışı" sayılırdı. Kayıt ilk olağan denetimde (Stop, doctor, sonraki commit) HEAD'de doğar:
    kaydın hiç olmadığı dönemin (0.7.0 öncesi geçmişin tamamı) kuralı aynen sürer, var olan kayıt etkilenmez."""
    st, head = _load_state(root), _head(root)
    if head is None:
        return {"head": None, "open": st.get("open") or []}
    if not st:
        if not seed:
            return {"head": head, "open": [], UNSEEDED: True}
        st = {"head": head, "open": []}
        _save_state(root, st)
        return st
    before = (st["head"], list(st["open"]))
    if st["head"] != head:
        st["open"] = _merge_open(st["open"], _foreign(root, st["head"], head, st["open"]))
        st["head"] = head
    if st["open"]:
        st["open"] = _unresolved(root, st["open"], head)
    if (st["head"], st["open"]) != before:
        _save_state(root, st)
    return st


def _advance(root: Path, st: dict) -> str:
    """Motorun kendi commit'inden sonra taban yeni HEAD olur; yalnız ebeveyni motorun bildiği HEAD ise (arada
    kullanıcının eşzamanlı commit'i varsa o bir sonraki denetimde incelensin diye taban yerinde kalır)."""
    r = _git(root, "log", "-1", "--format=%h %H %P")
    parts = r.stdout.split()
    if r.returncode != 0 or len(parts) < 2:
        return ""
    if st.get(UNSEEDED):
        return parts[0]
    if st.get("head") is None or st["head"] in parts[2:]:
        _save_state(root, {"head": parts[1], "open": st.get("open") or []})
    return parts[0]


def _merge_open(old: list[dict], new: list[dict]) -> list[dict]:
    keys = {(e["kind"], e["path"]) for e in old}
    out = [e for e in old if not (e["kind"] == TABAN and any(n["kind"] == TABAN for n in new))]
    return out + [e for e in new if e["kind"] == TABAN or (e["kind"], e["path"]) not in keys]


def _foreign(root: Path, base: str, head: str, known: list[dict]) -> list[dict]:
    skip = {e["path"] for e in known if e["kind"] != TABAN}
    if _is_ancestor(root, base, head):
        return _inspect(root, base, head, skip=skip)
    # Taban HEAD'in geçmişinde değil: geçmiş yeniden yazılmış (rebase, reset, --amend) ya da eşitlenmiş.
    # HEAD'deki her şey ortak ataya göre denetlenir; ortak ata yoksa yalnız "taban" kaydı açılır.
    r = _git(root, "merge-base", base, head)
    mb = r.stdout.strip() if r.returncode == 0 and _OID.fullmatch(r.stdout.strip()) else None
    note = {"kind": TABAN, "path": TABAN, "base": base, "commit": head,
            "reason": f"trusted base {base[:12]} is not in HEAD's history (rebase/reset/--amend or a sync); "
                      + (f"changes were checked against the common ancestor {mb[:12]}" if mb else "there is no common "
                         "ancestor, so the changes in between could not be checked")}
    return [note, *(_inspect(root, mb, head, skip=skip) if mb else [])]


def _tree_porc(root: Path, base: str, rev: str) -> list[tuple[str, str]]:
    """İki commit arasındaki değişen yollar, `_porcelain` biçiminde ("A ", "M ", "D ", "T ")."""
    r = _git(root, "diff", "--name-status", "-z", "--no-renames", "--no-ext-diff", "--no-textconv", base, rev, "--")
    if r.returncode != 0:
        raise RuntimeError(f"git diff: {(r.stderr or r.stdout).strip()[:200]}")
    items = r.stdout.split("\0")
    return [(items[i][:1] + " ", items[i + 1]) for i in range(0, len(items) - 1, 2) if items[i]]


def _inspect(root: Path, base: str, rev: str, skip=(), only=None) -> list[dict]:
    """`base..rev` arasında değişen yollara çalışma ağacı denetimlerinin aynısı, içerik `rev`'den okunarak:
    değişen/silinen not, log karşılığı olmayan yeni not, korumalı yapılandırma (günlük öneki ve eklenen
    satırlar dahil), gizli bilgi. Kökü (log satırı) diskten doğrulanır (index.unlogged_paths)."""
    porc = [(xy, p) for xy, p in _tree_porc(root, base, rev) if p not in skip and (only is None or p in only)]
    if not porc:
        return []
    ctx = _GuardCtx(root, _items(porc), base, rev)
    found = [("not", p, "changed or deleted in a commit made outside the engine") for p in _tampered(porc)]
    found += [("not", p, "no log entry, or its hash does not match") for p in unlogged(root, porc)]
    found += [("korumali", p, why) for p, why in guarded(root, porc, ctx=ctx)]
    found += [("gizli", p, why) for p, why in secret_suspects(root, porc, skip=[p for _, p, _ in found], ctx=ctx)]
    return [{"kind": k, "path": p, "reason": why, "base": base, "commit": _introduced(root, base, rev, p)}
            for k, p, why in found]


def _introduced(root: Path, base: str, rev: str, rel: str) -> str:
    """`rel`'e `base..rev` içinde ilk dokunan commit (geri alma iletisi için)."""
    r = _git(root, "log", "--reverse", "--format=%H", f"{base}..{rev}", "--", f":(literal){rel}")
    first = r.stdout.split()[:1] if r.returncode == 0 else []
    return first[0] if first else rev


def _unresolved(root: Path, opens: list[dict], head: str) -> list[dict]:
    """Hâlâ açık olanlar: yol tabanına göre yeniden incelenir; gizli bilgide commit geçmişte kaldıkça açıktır."""
    keep = [e for e in opens if e["kind"] == TABAN]
    groups: dict[str, list[dict]] = {}
    for e in opens:
        if e["kind"] != TABAN:
            groups.setdefault(e["base"], []).append(e)
    for base, ents in groups.items():
        if _git(root, "cat-file", "-e", f"{base}^{{commit}}").returncode != 0:
            keep += ents  # taban nesnesi yok: doğrulanamaz, açık kalır (kullanıcı onaylar)
            continue
        again = {e["path"] for e in _inspect(root, base, head, only={e["path"] for e in ents})}
        for e in ents:
            if e["path"] in again or (e["kind"] == "gizli" and _is_ancestor(root, e["commit"], head)):
                keep.append(e)
    return keep


def approve_history(root: Path, want: list[str]) -> list[dict]:
    """Kullanıcının onayladığı açık kayıtları kapatır (CLI `--onayla`, yalnız etkileşimli terminal)."""
    from .locking import WaitLock
    with WaitLock(Path(root) / ".locks" / "git.lock"):
        st = _sync_locked(root)
        if not st.get("head"):
            return []
        hit = [e for e in st["open"] if any(e["path"] == w or e["path"].startswith(w + "/") for w in want)]
        if hit:
            st["open"] = [e for e in st["open"] if e not in hit]
            _save_state(root, st)
        return hit


D14 = "d14"


def committed_d14(root: Path, want: list[str]) -> list[dict]:
    """Tam yolu verilen notlardan HEAD'deki sürümü köken satırıyla TUTMAYANLAR (motor dışı commit kaydı kapanmış olsa
    da doctor'un D14 gösterdiği hâl)."""
    out = []
    for rel in dict.fromkeys(w for w in want if w.startswith(IMMUTABLE_DIRS) and w.endswith(".md")):
        row = note_provenance(root, rel)
        head = _cat_batch(root, [f"HEAD:{rel}"]).get(f"HEAD:{rel}") if row else None
        if head and head[3] is not None and not _note_matches(row, head[3]):
            out.append({"kind": D14, "path": rel, "base": "", "commit": _introduced_head(root, rel),
                        "reason": "authored note changed after it was written (D14)"})
    return out


def _introduced_head(root: Path, rel: str) -> str:
    r = _git(root, "log", "-1", "--format=%H", "--", f":(literal){rel}")
    return r.stdout.strip() or "-"


# ---------------------------------------------------------------- bulguyu geri alma (S-140)
# Motor dışı commit'in bulgusu (ya da commit'lenmiş D14) kabuk kapısını gevşetmeden, motorun kendi komutuyla
# geri alınır (`bellek commit --geri-al <yol>`). Hedef yalnız GÜVENİLEN içeriktir: not için HEAD günlüğündeki köken
# satırının özetiyle tutan sürüm (D14 ölçütü; çalışma ağacındaki işlenmemiş satır sayılmaz), korumalı/gizli yol için
# güvenilen taban. Geçmiş yeniden yazılmaz; motor dışı commit geçmişte kalır, değişiklik istenirse yeniden uygulanır.
# Bulgusu olmayan yol, günlük (yalnız eklenir; geri almak meşru satırları da silerdi) ve taban kaydı plana girmez.
MAX_CERT_SCAN = 200  # köken sürümü aranırken HEAD'den geriye bakılan en çok commit


def revert_in_progress(root: Path) -> str | None:
    """Yarım kalmış `git revert` (çakışma ya da `--no-commit`): REVERT_HEAD'in gösterdiği commit, yoksa None."""
    r = _git(root, "rev-parse", "-q", "--verify", "REVERT_HEAD^{commit}")
    s = r.stdout.strip()
    return s if r.returncode == 0 and _OID.fullmatch(s) else None


def commit_paths(root: Path, rev: str) -> list[str]:
    """`rev` commit'inin ebeveynine göre değiştirdiği yollar."""
    r = _git(root, "diff-tree", "--no-commit-id", "-r", "-z", "--name-only", "--no-renames", "--root", rev)
    if r.returncode != 0:
        raise RuntimeError(f"git diff-tree: {(r.stderr or r.stdout).strip()[:200]}")
    return [p for p in r.stdout.split("\0") if p]


def abort_revert(root: Path) -> None:
    """Yarım revert'i bırakır (`git revert --abort`: revert'in getirdiği değişiklikler geri gider, ilgisiz yerel
    değişiklik kalır). Yalnız bulgulu commit'in revert'i için çağrılır (CLI denetler)."""
    r = _git(root, "revert", "--abort")
    if r.returncode != 0 or revert_in_progress(root):
        raise RuntimeError(f"git revert --abort: {(r.stderr or r.stdout).strip()[:200]}")


def note_provenance(root: Path, rel: str) -> dict | None:
    """Notun HEAD'deki günlükte son köken satırı (write/adopt; doctor D14 ile aynı seçim). Commit'lenmemiş günlük
    satırı sayılmaz: çalışma ağacına eklenen sahte satır geri alma hedefini seçtiremez."""
    nid = Path(rel).stem
    r = _git(root, "grep", "-h", "-F", "-e", json.dumps(nid), "HEAD", "--", ":(glob)log/????-??-??.jsonl")
    out = None
    for line in r.stdout.splitlines() if r.returncode == 0 else ():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("op") in ("write", "adopt") and row.get("id") == nid \
                and row.get("path") == rel:
            out = row
    return out


def _note_matches(row: dict, data: bytes) -> bool:
    want = row.get("file_sha256")
    if isinstance(want, str) and want not in ("", "-"):
        return hashlib.sha256(data).hexdigest() == want
    from . import frontmatter, schema
    try:
        meta, body = frontmatter.parse(data.decode("utf-8", errors="replace"))
        return schema.content_hash(meta, body) == row.get("content_hash")
    except Exception:  # noqa: BLE001 — ayrıştırılamayan içerik köken sürümü değildir
        return False


def note_certified_rev(root: Path, rel: str, row: dict) -> str | None:
    """Notun köken satırıyla tutan en yeni sürümünü taşıyan commit (HEAD'den geriye), yoksa None."""
    r = _git(root, "log", "-n", str(MAX_CERT_SCAN), "--format=%H", "HEAD", "--", f":(literal){rel}")
    revs = [c for c in r.stdout.split() if _OID.fullmatch(c)] if r.returncode == 0 else []
    blobs = _cat_batch(root, [f"{c}:{rel}" for c in revs])
    for c in revs:
        ent = blobs.get(f"{c}:{rel}")
        if ent and ent[1] == "blob" and ent[3] is not None and _note_matches(row, ent[3]):
            return c
    return None


def note_certified(root: Path, rel: str) -> bool:
    """Çalışma ağacındaki not HEAD günlüğündeki köken satırıyla tutuyor mu (geri alınmış not commit'e girebilsin)."""
    p = Path(root) / rel
    row = note_provenance(root, rel)
    try:
        return row is not None and p.is_file() and not p.is_symlink() and _note_matches(row, p.read_bytes())
    except OSError:
        return False


def _in_rev(root: Path, rev: str, rel: str) -> bool:
    return _git(root, "cat-file", "-e", f"{rev}:{rel}").returncode == 0


def restore_plan(root: Path, want: list[str], hist: list[dict]) -> tuple[list[dict], list[tuple[str, str]]]:
    """Commit'lenmiş bulgular için geri alma planı: ([{path, rev|None (sil), commit, reason}], [(yol, neden)]).
    `want` öğesi yol ya da dizin önekidir; açık motor dışı commit kaydıyla eşlenir. Kaydı olmayan not yalnız tam
    yolla ve HEAD'deki sürümü köken satırıyla tutmuyorsa (commit'lenmiş D14) plana girer."""
    plan, refused, seen = [], [], set()
    rows = [e for e in hist if e["kind"] != TABAN]
    for w in want:
        for e in [e for e in rows if e["path"] == w or e["path"].startswith(w + "/")]:
            p = e["path"]
            if p in seen:
                continue
            seen.add(p)
            item = {"path": p, "commit": e["commit"], "reason": e["reason"]}
            if guard_class(p) == "log":
                refused.append((p, "günlük yalnız eklenir, geri alınmaz (`git diff` ile incele)"))
                continue
            if p.startswith(IMMUTABLE_DIRS):
                row = note_provenance(root, p)
                if row is not None:
                    rev = note_certified_rev(root, p, row)
                    if rev is None:
                        refused.append((p, "köken satırıyla tutan sürüm geçmişte bulunamadı"))
                    else:
                        plan.append({**item, "rev": rev})
                    continue
            else:
                r = _git(root, "rev-list", f"{e['base']}..HEAD", "--", f":(literal){p}")
                if r.returncode != 0 or len(r.stdout.split()) > 1:
                    refused.append((p, f"tabandan ({e['base'][:12]}) sonra birden çok commit dokundu; tabana dönmek "
                                       "aradaki değişikliği de siler, kararı kullanıcı verir"))
                    continue
            plan.append({**item, "rev": e["base"] if _in_rev(root, e["base"], p) else None})
        if w in seen or not (w.startswith(IMMUTABLE_DIRS) and w.endswith(".md")) or not _in_rev(root, "HEAD", w):
            continue
        row = note_provenance(root, w)
        if row is None:
            continue
        head = _cat_batch(root, [f"HEAD:{w}"]).get(f"HEAD:{w}")
        if not head or head[3] is None or _note_matches(row, head[3]):
            continue  # HEAD sürümü doğru: commit'lenmiş D14 yok (çalışma ağacı değişikliği ayrıca geri alınır)
        seen.add(w)
        rev = note_certified_rev(root, w, row)
        if rev is None:
            refused.append((w, "köken satırıyla tutan sürüm geçmişte bulunamadı"))
            continue
        last = _git(root, "log", "-1", "--format=%H", "HEAD", "--", f":(literal){w}").stdout.strip()
        plan.append({"path": w, "rev": rev, "commit": last,
                     "reason": "authored note changed after it was written (D14)"})
    return plan, refused


def restore_landed(root: Path, it: dict) -> bool:
    """Plan öğesi HEAD'e girdi mi: yol HEAD'de `rev`'deki nesneyle aynı (ya da `rev` None ise HEAD'de yok). Açık kaydın
    kapanması tek başına yetmez: köken denetimi diskten yapılır, diskten silinmiş ama HEAD'de duran not da kapanmış
    görünürdü."""
    p = it["path"]
    if not it["rev"]:
        return not _in_rev(root, "HEAD", p)
    a = _git(root, "rev-parse", "-q", "--verify", f"HEAD:{p}")
    b = _git(root, "rev-parse", "-q", "--verify", f"{it['rev']}:{p}")
    return a.returncode == 0 and b.returncode == 0 and a.stdout.strip() == b.stdout.strip()


def apply_restore(root: Path, plan: list[dict]) -> None:
    """Planı çalışma ağacına uygular (git kilidi altında): yol `rev`'deki hâline döner, `rev` None ise silinir."""
    from .locking import WaitLock
    with WaitLock(Path(root) / ".locks" / "git.lock", timeout=_lock_wait()):
        for it in plan:
            p = it["path"]
            if it["rev"]:
                r = _git(root, "checkout", it["rev"], "--", f":(literal){p}")
                if r.returncode != 0:
                    raise RuntimeError(f"{p}: {(r.stderr or r.stdout).strip()[:200]}")
                continue
            _git(root, "rm", "-q", "--cached", "--ignore-unmatch", "--", f":(literal){p}")
            (Path(root) / p).unlink(missing_ok=True)


# ---------------------------------------------------------------- senkronla gelen commit'ler (S-59)
# Başka cihazın commit'leri bu makinede motor tarafından atılmadı; ama `bellek sync` onları GETİREN ve
# BÜTÜNLEŞTİREN komuttur. Denetim yine yapılır: gelen commit'ler ortak atalarına göre, yerel bir commit'in
# geçeceği aynı denetimlerden (değişen not, log karşılığı, korumalı yapılandırma, gizli bilgi) geçirilir.
# Sonra bütünleşme ucu güvenilen taban sayılır: aksi hâlde her eşitleme "tahribat" alarmı çakardı.
# Yerel kurcalama tespiti zayıflamaz: güven yalnız `sync`in gerçekten bütünleştirdiği uç için ve yalnız o
# inceleme geçtikten sonra verilir; sonraki yerel commit yine taban farkı olarak denetlenir.

def inspect_range(root: Path, base: str, rev: str, skip=()) -> list[dict]:
    """`base..rev` arasındaki değişiklikleri çalışma ağacı denetimlerinin aynısıyla inceler."""
    if not base or not rev or base == rev:
        return []
    return _inspect(root, base, rev, skip=skip)


def record_integration(root: Path, head: str, findings=(), remotes: dict | None = None) -> dict:
    """`bellek sync` bütünleşmesini güvenilen tabana yazar: gelen commit'lerin bulguları açık kayıt olur,
    taban bütünleşme commit'ine ilerler (böylece birleşim çakışması çözümü yeniden "yabancı commit" sayılmaz)."""
    from .locking import WaitLock
    with WaitLock(Path(root) / ".locks" / "git.lock", timeout=_lock_wait()):
        st = _load_state(root) or {"head": head, "open": []}
        st["open"] = _merge_open(st.get("open") or [], list(findings))
        st["head"] = head
        if remotes:
            st["remotes"] = {**(st.get("remotes") or {}), **remotes}
        if st["open"]:
            st["open"] = _unresolved(root, st["open"], head)
        _save_state(root, st)
        return st


# ---------------------------------------------------------------- cihaz dalları (S-128, P2)
# `cihazlar.mod` "dalli" iken her cihaz yalnız kendi `cihaz/<id>` dalına gönderir, ana dalı yalnız yönetici
# günceller. Rol ve mod `cihaz` modülünden (P1) okunur; modül yoksa ya da politika okunamıyorsa davranış bugünkü
# gibidir (tek dal). Bu bölüm `device_id` bölümüne dokunmaz.
DEVICE_BRANCH_PREFIX = "cihaz/"
MOD_TEK = "tek-dal"
MOD_DALLI = "dalli"
ROL_YONETICI = "yonetici"
ROL_UYDU = "uydu"
# Yöneticiye ait yollar: cihaz dalından gelen değişikliği ana dala alınmaz, bulgu olarak gösterilir.
YONETICI_YOLLARI = (POLICY_FILE, "AGENTS.md", "skills/", "pinned/", "current/", MOTOR_DIR, LAUNCHER_FILE)
# Uydunun hiç commit etmediği yollar: yönetici üretir, uydu yerelde üretip yerelde tutar.
UYDU_TUTULAN = ("current/", "pinned/")
_BRANCH_ID = re.compile(r"[0-9A-Za-z][0-9A-Za-z._-]{0,63}")


def device_branch(dev_id: str) -> str:
    """Cihazın uzak dal adı. Kimlik git dal adına güvenli değilse ValueError (yol ayırıcı, `..`, `.lock`)."""
    if not isinstance(dev_id, str) or not _BRANCH_ID.fullmatch(dev_id) or ".." in dev_id \
            or dev_id.endswith((".", ".lock")):
        raise ValueError(f"cihaz kimliği dal adı olamaz: {dev_id!r}")
    return DEVICE_BRANCH_PREFIX + dev_id


def yonetici_yolu(rel: str) -> bool:
    return any(rel == p or (p.endswith("/") and rel.startswith(p)) for p in YONETICI_YOLLARI)


def uydu_tutar(rel: str) -> bool:
    return rel.startswith(UYDU_TUTULAN)


def cihaz_durumu(root: Path) -> dict:
    """{"mod", "rol", "id"}: P1'in `cihaz` arayüzünden. Arayüz yoksa ya da hata verirse tek dal (fail-safe:
    bugünkü davranış); rol okunamazsa uydu (ana dala yazmamak güvenli taraftır)."""
    try:
        from . import cihaz  # type: ignore[attr-defined]
    except ImportError:
        return {"mod": MOD_TEK, "rol": ROL_YONETICI, "id": device_id()}
    try:
        mod = cihaz.mod(root)
    except Exception:  # noqa: BLE001 — politika okunamadı: bugünkü davranış
        mod = MOD_TEK
    if mod != MOD_DALLI:
        return {"mod": MOD_TEK, "rol": ROL_YONETICI, "id": device_id()}
    try:
        rol = ROL_YONETICI if cihaz.yonetici_mi(root) else ROL_UYDU
    except Exception:  # noqa: BLE001
        rol = ROL_UYDU
    try:
        k = cihaz.kimlik()
    except Exception:  # noqa: BLE001
        k = None
    dev = k.get("id") if isinstance(k, dict) else k
    return {"mod": MOD_DALLI, "rol": rol, "id": dev if isinstance(dev, str) and dev else device_id()}


def uydu_dalli(root: Path) -> bool:
    d = cihaz_durumu(root)
    return d["mod"] == MOD_DALLI and d["rol"] == ROL_UYDU


def cihaz_kaydi_tazele(root: Path, now: str) -> dict | None:
    """Senkron öncesi bu cihazın kasadaki `cihazlar/<id>.json` kaydını tazeler (P1 `cihaz.kayit_tazele`; günde en
    çok bir kez yazar, tanıtılmamış cihazda yazmaz). Arayüz yoksa ya da hata verirse None: senkron düşmez."""
    try:
        from . import cihaz  # type: ignore[attr-defined]
        return cihaz.kayit_tazele(root, now)
    except Exception:  # noqa: BLE001 — kayıt bilgi amaçlıdır, senkronu durdurmaz
        return None
