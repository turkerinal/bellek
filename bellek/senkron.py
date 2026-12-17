"""Çok cihazlı senkron (S-59): vault'u private bir uzak depo üzerinden eşitler.

Akış: bekleyen değişiklikleri motor commit'iyle işle → `fetch` → uzak dalı **merge** ile bütünleştir
(rebase DEĞİL: başka cihazın commit kimlikleri değişmesin) → `log/*.jsonl` çakışmalarını birleşimle çöz →
gelen commit'leri aynı denetimlerden geçir → indeksi tazele → (yalnız kullanıcı isterse) `push`.

Sınırlar (dürüst):
- Push D2'nin istisnasıdır ve elle çalıştırmada YALNIZ kullanıcının etkileşimli terminalinden yapılır; ajan
  oturumunda `bellek sync` getirir/bütünleştirir ama göndermez (`push=False`). Tek istisna OTOMATİK senkron
  (S-61): onay `policy.json`dadır (insan vermiş, ajan kendi kendine veremez) ve her push öncesi uzak deponun
  private olduğu doğrulanır.
- Uzak depo GİZLİ olmalıdır. Elle ya da otomatik her push öncesi doğrulanır (S-75): GitHub'da API
  (`github.repo_is_private`), ulaşılamazsa ve öteki tüm platformlarda kimliksiz okuma denemesi (`anonim_okunur`).
  Herkese açık ya da doğrulanamayan uzağa gönderilmez; yalnız yerel yol/file:// denetimsizdir.
- `notes/` ve öteki dosyalarda çakışma varsa birleştirme iptal edilir (`git merge --abort`): yarım
  birleşme bırakılmaz, uzak depoya hiçbir şey gönderilmez.
- Birleşim sürücüsünün (`merge=union`) kimliği `.gitattributes` ile sabittir; depoda `merge.*.driver`
  tanımlıysa komut ÇALIŞTIRABİLECEĞİ için senkron reddedilir (doctor `repo_exec_hazards` ile aynı sınıf).

Bu modül YAPMAZ: not yazmaz, denetim kararı vermez (vcs), indeks şemasını değiştirmez.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from . import constants as C, index, vcs

NETWORK_TIMEOUT = 120  # sn: fetch/push bütçesi (yerel git çağrıları da bu bütçe içinde)
PRIVATE_WARNING = ("uzak depo GİZLİ olmalı: her gönderimden önce doğrulanır, herkese açık depoya gönderilmez; "
                   "depoya notlar, oturum kimlikleri ve mutlak yollar gider")
# Otomatik senkronun durumu (doğrulama önbelleği + son sonuçlar): git DIŞI, `.index` gibi atılabilir.
DURUM_FILE = ".index/senkron-durum.json"
AYAR = "senkron"

# Uzak adres şemaları: yalnız veri taşıyan protokoller. `ext::` gibi taşıyıcılar komut çalıştırır.
# scp biçimi (`kullanici@makine:yol`): kullanıcı ve makine `-` ile başlayamaz (ssh'a seçenek olarak geçerdi,
# CVE-2017-1000117 sınıfı); makine boşluk ya da `/` içeremez.
_URL_OK = re.compile(r"^(https?://|ssh://|git://|file://|[A-Za-z0-9._][A-Za-z0-9._-]*@[^:/\s-][^:/\s]*:|/|\.\.?/|~/)")
# Windows yerel yolu: sürücü harfi (C:\ ya da C:/), UNC (\\sunucu\pay) ya da .\ / ..\ . POSIX'te kabul edilmez:
# orada `C:\x` git'e scp biçimli ssh adresi gibi görünür.
_URL_OK_NT = re.compile(r"^([A-Za-z]:[\\/]|\\\\[^\\/]+[\\/]|\.\.?\\)")


def url_ok(url: str, nt: bool | None = None) -> bool:
    """Uzak adres güvenli bir taşıyıcı mı (ext::/fd:: gibi komut çalıştıranlar hayır)?"""
    if _URL_OK.match(url):
        return True
    return bool((os.name == "nt" if nt is None else nt) and _URL_OK_NT.match(url))


_DRIVER_CFG = re.compile(r"^(merge\..*\.(driver|name)|core\.(sshcommand|gitproxy)|credential\..*)$", re.I)


class SyncError(RuntimeError):
    """Senkron reddedildi/başarısız: ileti kullanıcıya olduğu gibi gösterilir."""


_CRED = re.compile(r"^([A-Za-z][A-Za-z0-9+.-]*://)([^/@]+)@")


def mask_url(url: str | None) -> str | None:
    """Adres içindeki kimlik bilgisini (`kullanici:parola@`, `belirtec@`) gösterimden siler; ssh `git@` kalır."""
    if not isinstance(url, str):
        return url
    m = _CRED.match(url)
    if not m or (m.group(1).lower() in ("ssh://", "git://") and ":" not in m.group(2)):
        return url
    return m.group(1) + "***@" + url[m.end():]


def _out(r: subprocess.CompletedProcess) -> str:
    text = (r.stderr or r.stdout or "").strip()
    return " ".join(text.split())[:300]


KIMLIK_IPUCU = "kimlik yardımcısı yanıt vermiyor olabilir (anahtarlık kilitli?)"


def _net_env(root: Path | None = None) -> dict:
    """Ağa çıkan git çağrılarının ortamı: terminal/anahtarlık istemi kapalı. Kilitli bir anahtarlıkta
    kimlik yardımcısı (gh, GCM) kullanıcıdan yanıt bekleyip asılı kalabilir: GIT_TERMINAL_PROMPT=0,
    GCM_INTERACTIVE=never."""
    return {**vcs._net_env(root, kasa=True), "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}


def _git_net(root: Path, *args: str, timeout: float | None = None) -> subprocess.CompletedProcess:
    """Uzak git çağrısı (fetch/push): kendi oturumunda/süreç grubunda başlar; zaman aşımında TÜM grup
    öldürülür, böylece git'in başlattığı kimlik yardımcısı ve torunları öksüz kalmaz."""
    import signal
    from . import _proc
    limit = vcs._timeout() if timeout is None else (
        timeout if vcs.remaining() is None else min(timeout, vcs._timeout()))
    cmd = ["git", *vcs.SAFE_CFG, "-C", str(root), *args]
    kw = {} if os.name == "nt" else {"start_new_session": True}
    proc = subprocess.Popen(cmd, cwd=str(root), env=_net_env(root), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", **kw)
    try:
        out, err = proc.communicate(timeout=limit)
    except subprocess.TimeoutExpired:
        # Önce SIGTERM (git ref/index .lock dosyalarını temizler; SIGKILL'de artık kalıp sonraki senkronu
        # kilitlerdi), 2 sn sonra hâlâ yaşayan ağaç SIGKILL (asılı kimlik yardımcısı öksüz kalmaz).
        if os.name != "nt":
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                pass
        try:
            proc.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            pass
        _proc.kill_tree(proc)  # git çıkmış olsa da grupta kalan torunlar için
        try:
            proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        if limit < vcs.TIMEOUT:  # süreyi bütçe kısalttı: arıza değil, erteleme (vcs._run ile aynı anlam)
            raise vcs.Deferred("kanca bütçesi doldu (git çağrısı süresinde bitmedi)") from None
        raise
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def _timeout_error(islem: str, rem: str) -> str:
    return f"{islem} zaman aşımı ({rem}): {KIMLIK_IPUCU}"


def _rev(root: Path, ref: str) -> str | None:
    r = vcs._git(root, "rev-parse", "-q", "--verify", f"{ref}^{{commit}}")
    return r.stdout.strip() if r.returncode == 0 else None


def _head(root: Path) -> str | None:
    return _rev(root, "HEAD")


def _branch(root: Path) -> str | None:
    r = vcs._git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def list_remotes(root: Path) -> list[str]:
    r = vcs._git(root, "remote")
    return [x.strip() for x in r.stdout.splitlines() if x.strip()] if r.returncode == 0 else []


def remote_url(root: Path, name: str) -> str | None:
    r = vcs._git(root, "remote", "get-url", name)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


def resolve_remote(root: Path, want: str | None = None) -> str:
    """Kullanılacak uzak ad: istenen ad, yoksa `origin`, yoksa TEK uzak. Birden çoksa açık ad ister."""
    have = list_remotes(root)
    if want:
        if want not in have:
            raise SyncError(f"uzak depo yok: {want} (`bellek git remote <adres>`)")
        return want
    if "origin" in have:
        return "origin"
    if len(have) == 1:
        return have[0]
    if not have:
        raise SyncError("uzak depo tanımlı değil: önce `bellek git remote <adres>` (depo GİZLİ olmalı)")
    raise SyncError(f"birden çok uzak var ({', '.join(have)}); `--remote <ad>` ile seç")


def set_remote(root: Path, url: str, name: str = "origin") -> dict:
    """Uzak adresi yazar (`add` ya da `set-url`). Gizlilik DOĞRULANAMAZ: uyarı döner."""
    root, url = Path(root), url.strip()
    if not url:
        raise SyncError("uzak adres boş")
    if not url_ok(url):
        raise SyncError("desteklenmeyen uzak adres: https/ssh/git/file ya da yerel yol kullan "
                        "(ext:: gibi taşıyıcılar komut çalıştırır)")
    if mask_url(url) != url:
        raise SyncError("uzak adres kimlik bilgisi (kullanici:parola@ ya da belirteç@) içeremez: "
                        "ssh anahtarı ya da git kimlik yardımcısı (`gh auth login`) kullan")
    have = list_remotes(root)
    r = vcs._git(root, "remote", "set-url" if name in have else "add", name, url)
    if r.returncode != 0:
        raise SyncError(f"uzak adres yazılamadı: {_out(r)}")
    return {"remote": name, "url": url, "created": name not in have, "uyari": PRIVATE_WARNING}


def _config_hazards(root: Path) -> list[str]:
    """Senkronun çağıracağı ağ komutlarını ele geçirebilecek YEREL ayarlar (komut çalıştırır)."""
    r = vcs._git(root, "config", "--local", "--name-only", "--get-regexp", _DRIVER_CFG.pattern)
    if r.returncode != 0:
        return []
    return [k for k in dict.fromkeys(r.stdout.split()) if _DRIVER_CFG.match(k)]


# ---------------------------------------------------------------- gönderim hedefi (S-151)
# Kasanın gönderildiği depo İLK gönderimde sabitlenir. Her gönderimden önce git'in GERÇEKTEN gideceği adres (insteadOf
# ve pushInsteadOf uygulanmış, gönderimle aynı ortamda) bu sabitle karşılaştırılır; farklıysa gönderim soru sormadan
# REDDEDİLİR ve nedeni yazılır. Sabit `.git/` altındadır: korumalı yol (ajan yazamaz, düzeyi PIN değil yasak),
# commit'lenmez (geçmiş geri alınarak eskiye dönmez), `git clean` silmez. Değiştirmek yalnız kullanıcının kendi
# terminalinden: `bellek senkron hedef --sabitle` ya da `bellek git remote <adres>` (eski sabiti siler).
HEDEF_DOSYA = "bellek-senkron-hedef.json"
_YONLENDIREN_CFG = re.compile(r"^core\.(sshcommand|gitproxy)$", re.I)


def _git_dizini(root: Path) -> Path | None:
    g = Path(root) / ".git"
    if g.is_dir():
        return g
    r = vcs._git(root, "rev-parse", "--absolute-git-dir")
    return Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None


def hedef_yolu(root: Path) -> Path | None:
    g = _git_dizini(root)
    return g / HEDEF_DOSYA if g is not None else None


def hedef_oku(root: Path) -> dict | None:
    """Sabitlenmiş hedef: dict, yoksa None. Dosya var ama okunamıyor/bozuk: `{"bozuk": True}` (gönderim REDDEDİLİR;
    bozuk dosya ilk gönderim sayılıp yeniden sabitlenmez)."""
    p = hedef_yolu(root)
    if p is None or not p.exists():
        return None
    try:
        v = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"bozuk": True}
    return v if isinstance(v, dict) and isinstance(v.get("slug"), str) and v["slug"] else {"bozuk": True}


def hedef_yaz(root: Path, slug: str, now: str, kaynak: str) -> dict:
    p = hedef_yolu(root)
    if p is None:
        raise SyncError("git dizini bulunamadı; gönderim hedefi sabitlenemedi")
    v = {"slug": slug, "ts": now, "kaynak": kaynak}
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(v, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8", newline="")
    os.replace(tmp, p)
    return v


def hedef_sil(root: Path) -> bool:
    p = hedef_yolu(root)
    if p is None or not p.exists():
        return False
    p.unlink()
    return True


def _git_cikti(root: Path, *args: str, env: dict) -> list[str] | None:
    try:
        r = subprocess.run(["git", *vcs.SAFE_CFG, "-C", str(root), *args], cwd=str(root), env=env,
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return [x.strip() for x in r.stdout.splitlines() if x.strip()] if r.returncode == 0 else None


def etkin_hedef(root: Path, rem: str) -> dict:
    """Gönderimin gerçekten gideceği yer, gönderimle AYNI ortamda git'e sorulur (`remote get-url --push --all`
    insteadOf/pushInsteadOf'u uygular). `yazili`: kasanın kendi `.git/config`indeki adres (yönlendirme uygulanmamış).
    Dönüş: {urls, slug (tek hedef; birden çoksa None), yazili_slug, yerel (hiçbiri ağda değil), yonlendiren
    (kasa yapılandırmasındaki komut çalıştıran ssh/vekil ayarları)}."""
    root = Path(root)
    urls = _git_cikti(root, "remote", "get-url", "--push", "--all", rem, env=_net_env(root)) or []
    yazili = (_git_cikti(root, "config", "--local", "--get-all", f"remote.{rem}.pushurl", env=vcs._env())
              or _git_cikti(root, "config", "--local", "--get-all", f"remote.{rem}.url", env=vcs._env()) or [])
    ag = [u for u in urls if is_network_url(u)]
    slugs = sorted({_slug_of(u) for u in ag})
    yz = sorted({_slug_of(u) for u in yazili if is_network_url(u)})
    yon = [k for k in _config_hazards(root) if _YONLENDIREN_CFG.match(k)]
    return {"urls": [mask_url(u) for u in urls], "url": urls[0] if len(urls) == 1 else None,
            "slug": slugs[0] if len(slugs) == 1 else None, "slugs": slugs,
            "yazili_slug": yz[0] if len(yz) == 1 else None, "yerel": bool(urls) and not ag and not yz,
            "yonlendiren": yon}


def _hedef_ipucu() -> str:
    return ("hedefi sen değiştirdiysen kendi terminalinde `./bellek senkron hedef --sabitle` çalıştır "
            "(ajan oturumundan çalışmaz)")


def hedef_denetimi(root: Path, rem: str, now: str) -> dict:
    """Gönderimden hemen önce: git'in gideceği depo sabitlenmiş depo mu? `ok` False ise gönderim YAPILMAZ, soru
    sorulmaz; `neden` kullanıcıya yazılır. Sabit yoksa (ilk gönderim) yalnız kasa yapılandırmasındaki adres ile
    gerçekten gidilecek adres aynı depoysa sabitlenir."""
    e = etkin_hedef(root, rem)
    if e["yonlendiren"]:
        return {"ok": False, **e, "neden": f"kasa deposunda gönderimi başka komuta yönlendirebilen git ayarı var "
                f"({', '.join(e['yonlendiren'][:3])}); kaldır: `git -C <kasa> config --unset <anahtar>`"}
    if not e["urls"]:
        return {"ok": False, **e, "neden": f"'{rem}' uzağının gönderim adresi okunamadı"}
    if e["yerel"]:
        return {"ok": True, **e, "sabit": None}
    if not e["slugs"]:
        return {"ok": False, **e, "neden": f"gönderim, kasada yazılı depodan ({e['yazili_slug']}) başka bir yere "
                "yönlendiriliyor (git `insteadOf` ayarı); gönderilmedi"}
    if e["slug"] is None:
        return {"ok": False, **e, "neden": "gönderim birden çok depoya gidiyor (" + ", ".join(e["slugs"][:3]) +
                "); kasa tek bir private depoya gönderilir"}
    sabit = hedef_oku(root)
    if sabit is not None and sabit.get("bozuk"):
        return {"ok": False, **e, "sabit": None, "neden": "sabitlenmiş gönderim hedefi okunamıyor (dosya bozuk ya da "
                "değiştirilmiş); " + _hedef_ipucu()}
    if sabit is None:
        if e["yazili_slug"] != e["slug"]:
            return {"ok": False, **e, "sabit": None, "neden": f"gönderim, kasada yazılı depodan ({e['yazili_slug']}) "
                    f"başka bir depoya ({e['slug']}) yönlendiriliyor (git `insteadOf` ayarı); gönderilmedi"}
        sabit = hedef_yaz(root, e["slug"], now, "ilk_gonderim")
        return {"ok": True, **e, "sabit": sabit, "yeni_sabit": True}
    if sabit["slug"] != e["slug"]:
        return {"ok": False, **e, "sabit": sabit, "neden": f"gönderim hedefi değişmiş: sabit depo {sabit['slug']}, "
                f"şimdiki {e['slug']}; gönderilmedi. " + _hedef_ipucu()}
    return {"ok": True, **e, "sabit": sabit}


def hedef_sabitle(root: Path, rem: str, now: str) -> dict:
    """`bellek senkron hedef --sabitle` (yalnız insan): şimdiki hedefi sabitler. Yönlendirme varsa reddeder."""
    e = etkin_hedef(root, rem)
    if e["yonlendiren"]:
        raise SyncError(f"kasa deposunda gönderimi yönlendirebilen git ayarı var ({', '.join(e['yonlendiren'][:3])}); "
                        "önce kaldır")
    if e["yerel"] or not e["urls"]:
        raise SyncError(f"'{rem}' ağdaki bir depoyu göstermiyor; sabitlenecek hedef yok")
    if e["slug"] is None:
        raise SyncError("gönderim birden çok depoya gidiyor; tek adres bırak")
    if e["yazili_slug"] != e["slug"]:
        raise SyncError(f"gönderim, kasada yazılı depodan ({e['yazili_slug']}) başka bir depoya ({e['slug']}) "
                        "yönlendiriliyor (git `insteadOf` ayarı); önce o ayarı kaldır")
    return {**e, "sabit": hedef_yaz(root, e["slug"], now, "kullanici")}


def _unmerged(root: Path) -> list[str]:
    r = vcs._git(root, "diff", "--name-only", "--diff-filter=U", "-z")
    return [x for x in r.stdout.split("\0") if x] if r.returncode == 0 else []


def _is_log(p: str) -> bool:
    return bool(re.fullmatch(r"log/[^/]+\.jsonl", p))


def _stage(root: Path, stage: int, path: str) -> bytes:
    r = vcs._git_bytes(root, "show", f":{stage}:{path}", data=b"")
    return r.stdout if r.returncode == 0 else b""


def union_bytes(ours: bytes, theirs: bytes, base: bytes = b"") -> bytes:
    """Satır çokluklarının birleşimi: bizim sıramız korunur, KARŞI TARAFIN TABANA GÖRE EKLEDİĞİ satırlar
    sona eklenir. Ortak taban satırları çoğaltılmaz; iki tarafın da eklediği eşit satırlar (sayaç
    satırlarında anlamlıdır) korunur. Günlük okuyucuları sıraya bağlı değildir; köken imleci içerik
    değişince dosyayı baştan okur (index.sync_provenance)."""
    mine = ours.splitlines()
    left = Counter(base.splitlines())
    tail = []
    for line in theirs.splitlines():
        if left.get(line, 0) > 0:
            left[line] -= 1  # ortak taban satırı: bizde de var
        else:
            tail.append(line)
    return b"".join(line + b"\n" for line in [*mine, *tail])


def _resolve_logs(root: Path, paths: list[str]) -> None:
    """Yalnız günlük çakışmalarını birleşimle çözer; çözülemeyen yol varsa SyncError."""
    for p in paths:
        if not _is_log(p):
            raise SyncError(f"çakışma günlük dışı bir dosyada: {p}")
        merged = union_bytes(_stage(root, 2, p), _stage(root, 3, p), _stage(root, 1, p))
        (Path(root) / p).write_bytes(merged)
        r = vcs._git(root, "add", "--", p)
        if r.returncode != 0:
            raise SyncError(f"çakışma çözülemedi ({p}): {_out(r)}")


def _merge_in_progress(root: Path) -> bool:
    """`.git` dosya olabilir (worktree, --separate-git-dir): MERGE_HEAD'e yol değil git sorulur (S-74 B-3)."""
    return vcs._git(root, "rev-parse", "-q", "--verify", "MERGE_HEAD").returncode == 0


def _abort_merge(root: Path) -> str:
    """`merge --abort`; başarısızsa iletiye eklenecek not ("" = geri alındı)."""
    r = vcs._git(root, "merge", "--abort")
    return "" if r.returncode == 0 else f" (birleştirme geri alınamadı: {_out(r)})"


def _commit_merge(root: Path, message: str) -> str:
    r = vcs._git(root, "commit", "-q", "--no-gpg-sign", "-m", vcs._signed(message), ident=True)
    if r.returncode != 0:
        raise SyncError(f"birleşme commit'i yazılamadı: {_out(r)}")
    head = _head(root)
    if not head:
        raise SyncError("birleşme commit'i okunamadı")
    return head


def _counts(root: Path, local: str, tip: str) -> tuple[int, int]:
    r = vcs._git(root, "rev-list", "--left-right", "--count", f"{local}...{tip}")
    parts = r.stdout.split()
    try:
        return int(parts[0]), int(parts[1])
    except (IndexError, ValueError):
        return 0, 0


def _changed(root: Path, base: str, rev: str) -> list[str]:
    r = vcs._git(root, "diff", "--name-only", "-z", "--no-renames", base, rev, "--")
    return [x for x in r.stdout.split("\0") if x] if r.returncode == 0 else []


def gelen_baglantilar(root: Path, base: str, rev: str) -> list[str]:
    """`base..rev` arasında eklenen ya da sembolik bağlantıya dönüşen yollar (git kip 120000).

    Kasaya başka cihazdan gelen bir bağlantı (`notes/2027 -> ~/`, `isler/<id>/cikti.txt -> ~/.bashrc`) birleşince
    motorun sonraki yazımları onu izleyip kasa dışına yazardı. Var olan (yerelde zaten olan) bağlantılar sayılmaz."""
    r = vcs._git(root, "diff", "--raw", "-z", "--no-renames", "--no-abbrev", base, rev, "--")
    if r.returncode != 0:
        return []
    out, parca = [], r.stdout.split("\0")
    for i in range(0, len(parca) - 1, 2):
        meta, yol = parca[i], parca[i + 1]
        alan = meta.lstrip(":").split()
        if len(alan) >= 5 and alan[1] == "120000" and alan[4] in ("A", "M", "T"):
            out.append(yol)
    return out


def _baglanti_reddi(root: Path, base: str, tip: str, kaynak: str) -> None:
    bag = gelen_baglantilar(root, base, tip)
    if bag:
        raise SyncError(f"{kaynak} sembolik bağlantı getiriyor ({', '.join(bag[:5])}); kasa dışına yazımı açardı, "
                        "senkron birleştirmeye başlamadı — bağlantıyı gönderen cihazda kaldırıp düz dosya yap")


def _index_catch_up(root: Path, now: str) -> dict:
    _izinleri_sikilastir(root)
    try:
        index.ensure(root, now)
        return index.catch_up(root, now)
    except Exception as e:  # noqa: BLE001 — indeks türevdir: eşitleme başarısını düşürmez ama görünür olmalı
        return {"hata": f"{type(e).__name__}: {e}"}


def _izinleri_sikilastir(root: Path) -> list[str]:
    """Git dosya kipini taşımaz: öbür cihazdan gelen günlük (`log/*.jsonl`) burada umask'la (çoğu zaman 0644) açılır.
    Birleşmeden sonra hassas yolların grup/diğer bitleri kalkar (`doctor --fix-safe` ile aynı iş; içerik değişmez)."""
    try:
        from . import bakim
        return bakim.tighten(root)
    except Exception:  # noqa: BLE001 — izin düzeltmesi senkronu düşürmez; kalan gevşeklik doctor'da görünür
        return []


def run(root: Path, now: str, *, kontrol: bool = False, push: bool = False, remote: str | None = None) -> dict:
    """Senkronu yürütür. `kontrol=True`: yalnız fetch + rapor (birleştirme/push yok).
    `push=True` yalnız çağıran insan onayı verdiyse (CLI: etkileşimli terminal) geçirilmelidir."""
    from .locking import WaitLock, WriteLock
    root = Path(root)
    if not vcs.available():
        raise SyncError("git kurulu değil")
    if not vcs.is_repo(root):
        raise SyncError("vault bir git deposu değil (`bellek git init`)")
    rem = resolve_remote(root, remote)
    branch = _branch(root)
    if not branch:
        raise SyncError("HEAD dal üzerinde değil (ayrık HEAD); önce bir dala geç")
    url = remote_url(root, rem)
    from . import kasa
    if kasa.motor_deposu_mu(url):  # S-129: kasa motorun herkese açık deposuyla eşitlenmez (fetch dahil)
        raise SyncError(f"uzak '{rem}' bellek motorunun kendi deposunu gösteriyor; kasa oraya bağlanmaz. Kişisel kasa "
                        f"için private bir depo kullan: `git remote set-url {rem} <private depo adresi>`")
    res: dict = {"ok": False, "remote": rem, "branch": branch, "url": mask_url(url), "kontrol": kontrol,
                 "uyari": PRIVATE_WARNING, "push": False}
    added = vcs.ensure_attributes(root)
    if added:
        res["attributes_added"] = added
    cd = vcs.cihaz_durumu(root)
    if cd["mod"] == vcs.MOD_DALLI:
        return _run_dalli(root, now, res, cd, kontrol=kontrol, push=push)

    with vcs.budget(NETWORK_TIMEOUT):
        try:
            r = _git_net(root, "fetch", "--no-tags", "--prune", rem, timeout=NETWORK_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise SyncError(_timeout_error("fetch", rem)) from None
        except (subprocess.SubprocessError, vcs.Deferred) as e:
            raise SyncError(f"fetch başarısız ({rem}): {type(e).__name__}") from None
    if r.returncode != 0:
        raise SyncError(f"fetch başarısız ({rem}): {_out(r)}")
    ref = f"refs/remotes/{rem}/{branch}"
    tip = _rev(root, ref)
    local = _head(root)
    res["uzak_uc"] = tip
    res["yerel"] = local
    if not tip:
        res["uzak_dal_yok"] = f"{rem}/{branch} uzakta yok: ilk gönderim yapılacak"
        ahead, behind, incoming, conflict = 0, 0, [], []
    else:
        if not local:
            raise SyncError("yerel commit yok; önce `bellek commit`")
        mb = merge_base(root, local, tip)
        if not mb:
            raise SyncError(f"{rem}/{branch} ile ortak ata yok (ilgisiz geçmiş); senkron reddedildi")
        ahead, behind = _counts(root, local, tip)
        incoming = _changed(root, mb, tip)
        both = set(_changed(root, mb, local)) & set(incoming)
        conflict = sorted(p for p in both if not _is_log(p))
        res.update({"ortak_ata": mb, "ileri": ahead, "geri": behind,
                    "gelecek_dosyalar": incoming, "cakisma_adaylari": conflict})

    if kontrol:
        res["ok"] = True
        res["yapilacak"] = ("değişiklik yok" if behind == 0 else
                            f"{behind} commit getirilecek, {len(incoming)} dosya değişecek"
                            + (f"; çakışma adayı: {conflict[:5]}" if conflict else ""))
        return res

    # --- yazma yolu: kilit altında commit et ve bütünleştir
    merge_head = None
    inspect_exc: BaseException | None = None
    findings: list[dict] = []
    with WriteLock(root / ".locks" / "write.lock"):
        kayit = vcs.cihaz_kaydi_tazele(root, now)
        if kayit and kayit.get("yazildi"):
            res["cihaz_kaydi"] = kayit.get("yol")
        cres = vcs.commit(root, now, "bellek: senkron öncesi değişiklikler")
        res["commit"] = cres
        # Commit'e girmeyen (kurcalanmış/onay bekleyen) dosya bütün senkronu durdurmaz: canlı vault'ta tek bir
        # onay bekleyen başlatıcı 63 denemeyi düşürdü, uzak yedek saatlerce geride kaldı. Kalan dosya hazırlık
        # alanında değilse ve gelen değişikliklere değmiyorsa birleşme ve gönderim yalnız commit'lenmiş geçmişi
        # taşır; dosya çalışma ağacında kalır ve raporlanır. Değiyorsa (ya da hazırlık alanındaysa) durur.
        porc = vcs._porcelain(root)
        left = list(dict.fromkeys(p for _, p in porc))
        staged = [p for xy, p in porc if xy[:1] not in (" ", "?")]
        if left and (staged or set(left) & set(incoming)):
            raise SyncError(f"bekleyen değişiklikler işlenemedi (commit dışı {len(left)}: {left[:3]}); "
                            "senkron birleştirmeye başlamadı")
        if left:
            res["commit_disi"] = left
        if tip and behind:
            hz = _config_hazards(root)
            if hz:
                raise SyncError(f"depoda senkronun çalıştıracağı yerel git ayarı var: {hz[:5]} — "
                                "kaldır (`git config --unset <anahtar>`); aksi hâlde komut çalışabilir")
            with WaitLock(root / ".locks" / "git.lock", timeout=vcs._lock_wait()):
                local = _head(root)
                mb = merge_base(root, local, tip) if local else None
                if not mb:
                    raise SyncError("ortak ata bulunamadı; senkron reddedildi")
                _baglanti_reddi(root, mb, tip, f"{rem}/{branch}")
                pre = local
                r = vcs._git(root, "merge", "--no-commit", "--no-ff", "--no-edit", tip, ident=True)
                if r.returncode != 0:
                    bad = _unmerged(root)
                    if not bad:
                        raise SyncError(f"birleştirme başarısız: {_out(r)}{_abort_merge(root)}")
                    try:
                        _resolve_logs(root, bad)
                    except SyncError as e:
                        raise SyncError(f"{e}{_abort_merge(root)}") from None
                if _merge_in_progress(root):
                    merge_head = _commit_merge(root, f"bellek: senkron {rem}/{branch}")
                post = _head(root)
                res["merge"] = bool(merge_head)
                if post != pre:
                    try:
                        findings = vcs.inspect_range(root, mb, tip)
                    except BaseException as e:  # noqa: BLE001 — bütçe/zaman aşımı: birleşme yine de kaydedilir (B-8)
                        inspect_exc = e
            if merge_head:
                # İnceleme yarıda kesilse bile güvenilen taban birleşme commit'ine ilerler; yoksa uzaktan gelen her
                # değişiklik sonraki denetimde yalancı "motor dışı commit" olurdu. Bulgular tabandan yeniden doğar.
                vcs.record_integration(root, merge_head, findings, {f"{rem}/{branch}": tip})
            if inspect_exc is not None:
                raise inspect_exc
        res["indeks"] = _index_catch_up(root, now)
        res["bulgular"] = findings[:20]
        res["bulgu_sayisi"] = len(findings)

    # --- gönderim: yalnız kullanıcının açık isteğiyle; ajan oturumunda çağıran `push=False` geçirir
    if push:
        if not _gonder(root, res, rem, url, now, f"refs/heads/{branch}"):
            return res
    else:
        res["push_engellendi"] = PUSH_ENGEL
    res["ok"] = True
    return res


PUSH_ENGEL = ("bu çağrıda gönderim yok: otomatik senkron kapalı (açıkça kapatılmış) ya da `--no-push`; "
              "açmak için `bellek senkron otomatik --ac`, tek seferlik için terminalde `bellek sync`")


def _gonder(root: Path, res: dict, rem: str, url: str | None, now: str, hedef: str) -> bool:
    """Gizlilik kapısı + private doğrulaması + `push HEAD:<hedef>`. Başarısızsa `res`e nedeni yazar, False."""
    # Push öncesi kapı (S-60): geçmişte sır deseni ya da yarım tarama varsa ya da gelen commit'lerde
    # açık bulgu varsa gönderilmez — uzak depoya giden geçmiş geri alınamaz.
    from . import gizlilik
    # Yalnız bu uzağa gönderilecek nesneler taranır (S-91): fetch az önce izleme dallarını tazeledi.
    gz = gizlilik.push_check(root, remote=rem)
    if not gz.get("ok") or res.get("bulgu_sayisi"):
        res["ok"] = False
        res["gizlilik"] = {k: gz.get(k) for k in ("ok", "abs_paths", "emails", "scanned")} | {
            "secrets": [f"{s['path']}:{s.get('line') or '-'} ({s['pattern']})" for s in gz.get("secrets", [])[:10]]}
        res["push_hata"] = ("gönderim durduruldu: " + ("gizlilik taraması sır deseni buldu ya da tamamlanamadı — "
                            "`bellek gizlilik` ile incele" if not gz.get("ok") else "açık senkron bulgusu var — "
                            "`bellek doctor`"))
        return False
    # S-151: gönderimin gerçekten gideceği depo sabitlenmiş depo mu? Değilse soru sorulmadan reddedilir.
    hd = hedef_denetimi(root, rem, now)
    res["hedef"] = {k: hd.get(k) for k in ("slug", "urls", "yeni_sabit")} | {
        "sabit": (hd.get("sabit") or {}).get("slug")}
    if not hd["ok"]:
        res["ok"] = False
        res["push_hata"] = "gönderim durduruldu: " + hd["neden"]
        from . import audit
        audit.count(root, now, "senkron_hedef_red")
        return False
    if hd.get("url"):
        url = hd["url"]  # gizlilik, git'in gerçekten gideceği adreste doğrulanır
    # Uzak deponun herkese açık olmadığı elle gönderimde de doğrulanır (S-75): platform fark etmez.
    # Otomatik senkron aynı kararı az önce vermiştir; burada önbellekten döner.
    uzak = gizlilik_karari(root, url, now)
    res["gizlilik_dogrulama"] = uzak
    if not uzak.get("ok"):
        res["ok"] = False
        res["push_hata"] = ("gönderim durduruldu: uzak depo HERKESE AÇIK — vault yalnız gizli depoya gönderilir"
                            if uzak.get("public") else
                            "gönderim durduruldu: uzak deponun gizli olduğu doğrulanamadı (ağ yok ya da sunucu "
                            "kimliksiz okuma denemesine yanıt vermedi); sonra yeniden `bellek sync`")
        return False
    with vcs.budget(NETWORK_TIMEOUT):
        try:
            r = _git_net(root, "push", "--porcelain", rem, f"HEAD:{hedef}",
                         timeout=NETWORK_TIMEOUT)
        except subprocess.TimeoutExpired:
            res["ok"] = False
            res["push_hata"] = _timeout_error("gönderim", rem)
            return False
        except (subprocess.SubprocessError, vcs.Deferred) as e:
            res["ok"] = False
            res["push_hata"] = f"gönderim yarıda kaldı ({type(e).__name__}); yeniden `bellek sync`"
            return False
    if r.returncode != 0:
        res["ok"] = False
        res["push_hata"] = _out(r) + " — başka bir cihaz önce göndermiş olabilir; yeniden `bellek sync`"
        return False
    res["push"] = True
    return True


def merge_base(root: Path, a: str, b: str) -> str | None:
    """`a` ile `b`nin ortak atası; yoksa None (ilgisiz geçmiş)."""
    r = vcs._git(root, "merge-base", a, b)
    out = r.stdout.strip()
    return out if r.returncode == 0 and out else None


# ================================================================ cihaz dalları (S-128, `cihazlar.mod` = dalli)
# Her cihaz yalnız kendi `cihaz/<id>` dalına gönderir; ana dalı yalnız yönetici günceller. Her dalın tek yazarı
# olduğu için gönderimler ileri sarımdır, ana dalda yarış kalmaz. Uydu ana dalı VE öbür cihaz dallarını kendi
# yerel dalına birleştirir: yönetici kapalıyken de cihazlar birbirinin notlarını görür. Yönetici cihaz dallarını
# aynı denetimlerden (inspect_range) geçirip ana dala birleştirir. Cihaz dalından gelen yöneticiye ait yol
# (policy.json, AGENTS.md, skills/, pinned/, current/, motor) ana dala ALINMAZ: yöneticinin sürümü kalır, değişiklik
# bulgu olarak kaydedilir; sen onaylarsan elle alınır. Uydu da öbür uyduların bu yollardaki değişikliğini almaz.
# Yerelden ileri sarılabilen birleşme commit üretmez: aksi hâlde iki taraf boş birleşme commit'lerini her
# senkronda birbirine geri yollardı.

DALLI_BULGU_AZAMI = 50
_TRAILER_FMT = f"%(trailers:key={vcs.DEVICE_TRAILER},valueonly,separator=%x2C)"


def _fetch_args(rem: str) -> tuple[str, ...]:
    """Dallı modda bütün dallar getirilir: depo ayarındaki dar refspec cihaz dallarını kaçırmasın."""
    return ("fetch", "--no-tags", "--prune", rem, f"+refs/heads/*:refs/remotes/{rem}/*")


def _hedefler(root: Path, rem: str, branch: str) -> list[dict]:
    """Birleştirilecek uzak uçlar: önce ana dal, sonra cihaz dalları (ad sırasıyla). Kendi dalı da listededir:
    yeniden klonlanmış bir cihazın yerel dalı kendi eski gönderimlerini içermeyebilir."""
    out = []
    tip = _rev(root, f"refs/remotes/{rem}/{branch}")
    if tip:
        out.append({"dal": branch, "uc": tip, "ana": True})
    pre = f"refs/remotes/{rem}/{vcs.DEVICE_BRANCH_PREFIX}"
    r = vcs._git(root, "for-each-ref", "--format=%(refname)", pre)
    for ref in sorted(r.stdout.split()) if r.returncode == 0 else []:
        name = ref[len(f"refs/remotes/{rem}/"):]
        tip = _rev(root, ref)
        if tip and name != branch:
            out.append({"dal": name, "uc": tip, "ana": False})
    return out


def _is_ancestor(root: Path, a: str, b: str) -> bool:
    return vcs._git(root, "merge-base", "--is-ancestor", a, b).returncode == 0


def _trailers(root: Path, rng: str) -> list[str]:
    r = vcs._git(root, "log", "--no-merges", f"--format={_TRAILER_FMT}", rng)
    out: list[str] = []
    for line in r.stdout.splitlines() if r.returncode == 0 else []:
        out += [x.strip() for x in line.split(",") if x.strip()]
    return list(dict.fromkeys(out))


def _yolu_geri_al(root: Path, rel: str, pre: str) -> None:
    """Birleşme sırasında `rel`i birleşme öncesi (`pre`) sürümüne döndürür; orada yoksa siler."""
    lit = f":(literal){rel}"
    if vcs._git(root, "cat-file", "-e", f"{pre}:{rel}").returncode == 0:
        r = vcs._git(root, "checkout", pre, "--", lit)
    else:
        r = vcs._git(root, "rm", "-q", "-f", "--ignore-unmatch", "--", lit)
    if r.returncode != 0:
        raise SyncError(f"yöneticiye ait yol geri alınamadı ({rel}): {_out(r)}")


def _birlestir(root: Path, rem: str, hedef: dict, *, yonetici_yollari_tut: bool,
               korunabilir: frozenset[str] = frozenset()) -> dict:
    """Tek bir uzak ucu yerel dala birleştirir (git kilidi altında çağrılır). Dönüş: {pre, post, mb, merge,
    tutulan, korunan}. `yonetici_yollari_tut`: uçtan gelen yöneticiye ait yol değişikliği alınmaz (bulgu).
    `korunabilir`: çakışırsa bizim sürümle çözülecek yollar (`_korunabilir_yollar`); çözülenler `korunan`."""
    tip = hedef["uc"]
    pre = _head(root)
    mb = merge_base(root, pre, tip) if pre else None
    if not mb:
        raise SyncError(f"{rem}/{hedef['dal']} ile ortak ata yok (ilgisiz geçmiş); senkron reddedildi")
    _baglanti_reddi(root, mb, tip, f"{rem}/{hedef['dal']}")
    tutulan = sorted(p for p in _changed(root, mb, tip) if vcs.yonetici_yolu(p)) if yonetici_yollari_tut else []
    if mb == pre and not tutulan:
        r = vcs._git(root, "merge", "--ff-only", "-q", tip)
        if r.returncode != 0:
            raise SyncError(f"ileri sarım başarısız ({rem}/{hedef['dal']}): {_out(r)}")
        return {"pre": pre, "post": _head(root), "mb": mb, "merge": False, "tutulan": [], "korunan": []}
    korunan: list[str] = []
    r = vcs._git(root, "merge", "--no-commit", "--no-ff", "--no-edit", tip, ident=True)
    if r.returncode != 0:
        bad = _unmerged(root)
        if not bad:
            raise SyncError(f"birleştirme başarısız ({rem}/{hedef['dal']}): {_out(r)}{_abort_merge(root)}")
        # Cihaz dalındaki yöneticiye ait yol çakışması bizim sürümle çözülür (zaten alınmayacak). Ana daldan
        # gelen çakışma (iki cihaz aynı anda yönetici olmaya çalıştı) birleştirmeyi iptal eder.
        # Uyduda, yöneticinin almadığı yolda ana dalın yalnız "geri dönüşü" ile uydunun yeni değişikliği çakışırsa
        # (yönetici yolu değiştirmedi) bu iki yönetici değildir: uydunun sürümü korunur (S-128).
        korunan = sorted(p for p in bad if p in korunabilir and p not in tutulan)
        rest = [p for p in bad if p not in tutulan and p not in korunan]
        try:
            for p in bad:
                if p in tutulan or p in korunan:
                    _yolu_geri_al(root, p, pre)
            _resolve_logs(root, rest)
        except SyncError as e:
            ipucu = (" — policy.json çakışıyor: iki cihaz aynı anda yönetici olmaya çalışmış olabilir; "
                     "`bellek doctor` ve hangi cihazın yönetici olacağına sen karar ver") \
                if vcs.POLICY_FILE in rest else ""
            raise SyncError(f"{e} ({rem}/{hedef['dal']}){ipucu}{_abort_merge(root)}") from None
    try:
        for p in tutulan:
            _yolu_geri_al(root, p, pre)
    except SyncError as e:
        raise SyncError(f"{e}{_abort_merge(root)}") from None
    merged = False
    if _merge_in_progress(root):
        _commit_merge(root, f"bellek: senkron {rem}/{hedef['dal']}")
        merged = True
    return {"pre": pre, "post": _head(root), "mb": mb, "merge": merged, "tutulan": tutulan,
            "korunan": korunan}


def _policy_at(root: Path, rev: str) -> dict | None:
    r = vcs._git(root, "show", f"{rev}:{vcs.POLICY_FILE}")
    try:
        v = json.loads(r.stdout) if r.returncode == 0 else None
    except ValueError:
        return None
    return v if isinstance(v, dict) else None


def _yalniz_cihazlar(root: Path, a: str, b: str) -> bool:
    """Ana daldan gelen politika değişikliği YALNIZ `cihazlar` anahtarında mı (yönetici devri)? Bu anahtarı
    yönetici insan onayıyla yazar (P1); ancak o zaman bulgu sayılmaz, uydu yeni rolünü öğrenir. Politikanın
    başka her değişikliği bugünkü gibi bulgudur (`bellek commit --onayla policy.json`)."""
    x, y = _policy_at(root, a), _policy_at(root, b)
    if x is None or y is None:
        return False
    x.pop("cihazlar", None)
    y.pop("cihazlar", None)
    return x == y


def _ana_dalin_onceki_ucu(root: Path, local: str, tip: str) -> str | None:
    """Ana dalın (`tip`) ilk ebeveyn zincirinde bu cihazın zaten bildiği (`local`in geçmişindeki) ilk commit:
    uydunun ana daldan en son aldığı hâl. Bulunamazsa ya da doğrulanamazsa None (çağıran bulguyu bırakır)."""
    r = vcs._git(root, "rev-list", "--first-parent", tip, f"^{local}")
    if r.returncode != 0:
        return None
    yeni = r.stdout.split()
    if not yeni:
        return None
    p = vcs._git(root, "rev-parse", "-q", "--verify", f"{yeni[-1]}^1")
    onceki = p.stdout.strip() if p.returncode == 0 else ""
    return onceki if onceki and _is_ancestor(root, onceki, local) else None


def _blob(root: Path, rev: str, rel: str) -> str:
    r = vcs._git(root, "rev-parse", "-q", "--verify", f"{rev}:{rel}")
    return r.stdout.strip() if r.returncode == 0 else ""


def _alinmayan_geri_donusler(root: Path, local: str, tip: str, found: list[dict]) -> tuple[list[dict], list[str]]:
    """Uydu, ana dalı alırken: yöneticinin ALMADIĞI kendi yönetici yolu değişikliği (S-128 P2) ana dalla geri
    döner; bu yeni bir içerik değil, ana dalda zaten var olan sürümdür. Yol ana dalda, uydunun ondan en son aldığı
    hâlden beri değişmediyse (aynı blob ya da ikisinde de yok) bulgu sayılmaz, ayrıca bildirilir: aksi hâlde uydu
    kendi dalını göndermeyi `commit --onayla` gelene dek durdururdu. Ana dalda yolu yönetici GERÇEKTEN değiştirdiyse
    (yeni içerik) bulgu aynen kalır; gizli bilgi bulgusu hiç düşmez. Dönüş: (kalan bulgular, geri dönen yollar)."""
    aday = [f for f in found if f.get("kind") != "gizli" and vcs.yonetici_yolu(f.get("path") or "")]
    if not aday:
        return found, []
    onceki = _ana_dalin_onceki_ucu(root, local, tip)
    if not onceki:
        return found, []
    geri = sorted({f["path"] for f in aday if _blob(root, tip, f["path"]) == _blob(root, onceki, f["path"])})
    gizli = {f["path"] for f in found if f.get("kind") == "gizli"}
    geri = [p for p in geri if p not in gizli]
    return [f for f in found if f["path"] not in geri], geri


_MOTOR_YAZIMI = tuple(p for p in vcs.ENGINE_WRITES if p != vcs.POLICY_FILE)


def _motor_yazimi(rel: str) -> bool:
    """Yöneticinin motor komutlarının (`update`, `install --refresh`) yazdığı yol; `policy.json` dışarıda kalır."""
    return any(rel == p or (p.endswith("/") and rel.startswith(p)) for p in _MOTOR_YAZIMI)


def _politika_yonetici(root: Path, rev: str) -> str | None:
    r = vcs._git(root, "show", f"{rev}:{vcs.POLICY_FILE}")
    if r.returncode != 0:
        return None
    try:
        v = (json.loads(r.stdout) or {}).get("cihazlar")
    except ValueError:
        return None
    y = v.get("yonetici") if isinstance(v, dict) else None
    return y if isinstance(y, str) and y else None


def _yalniz_yonetici_motoru(root: Path, base: str, tip: str, rel: str, yid: str) -> bool:
    """`base..tip` arasında `rel`e dokunan her commit yöneticinin motor commit'i mi (konu `bellek: `, cihaz damgası
    yalnız yönetici) ve `tip`teki içerik o commit'lerin sonuncusununki mi (birleşme commit'i yolu sonradan
    değiştirmedi)? Doğrulanamayan her durum False (bulgu kalır)."""
    r = vcs._git(root, "log", "--no-merges", f"--format=%H%x00%s%x00{_TRAILER_FMT}%x1e", f"{base}..{tip}",
                 "--", f":(literal){rel}")
    if r.returncode != 0:
        return False
    kayitlar = [k.strip("\n") for k in r.stdout.split("\x1e") if k.strip()]
    if not kayitlar:
        return False
    for k in kayitlar:
        parca = k.split("\x00")
        if len(parca) != 3 or not parca[1].startswith("bellek: "):
            return False
        damga = [x.strip() for x in parca[2].split(",") if x.strip()]
        if damga != [yid]:
            return False
    son = kayitlar[0].split("\x00")[0].strip()
    return _blob(root, tip, rel) == _blob(root, son, rel)


def _yonetici_motor_guncellemesi(root: Path, base: str, tip: str, found: list[dict]) -> tuple[list[dict], list[str]]:
    """Uydu, ana dalı alırken: yöneticinin kendi motor komutuyla yazdığı motor, başlatıcı, host ve skill dosyası
    değişikliği (P3: motoru yalnız yönetici günceller, uyduya senkronla gelir) motor dışı değişiklik bulgusu
    sayılmaz; aksi hâlde her motor güncellemesi her uyduda doctor HATA'sı bırakır, uydu (çoğu zaman etkileşimli
    terminali olmayan bulut cihazı) onu `commit --onayla` ile kapatamaz. Şartlar: yönetici aralığın iki ucunda aynı
    cihaz, yola dokunan her commit onun `bellek: ` commit'i, gizli bilgi bulgusu hiç düşmez, `policy.json` kapsam
    dışı. Dönüş: (kalan bulgular, kabul edilen yollar)."""
    aday = sorted({f["path"] for f in found if f.get("kind") != "gizli" and _motor_yazimi(f.get("path") or "")})
    if not aday:
        return found, []
    yid = _politika_yonetici(root, tip)
    if not yid or _politika_yonetici(root, base) != yid:
        return found, []
    gizli = {f["path"] for f in found if f.get("kind") == "gizli"}
    kabul = [p for p in aday if p not in gizli and _yalniz_yonetici_motoru(root, base, tip, p, yid)]
    return [f for f in found if f["path"] not in kabul], kabul


def _acik_motor_bulgularini_kapat(root: Path, tip: str) -> list[str]:
    """Uydu: eski motorun (yönetici kuralı yokken) açık bıraktığı, yöneticinin motor commit'inden gelen bulguları
    aynı şartla kapatır. Dönüş: kapatılan yollar."""
    from .locking import WaitLock
    if not tip:
        return []
    with WaitLock(Path(root) / ".locks" / "git.lock", timeout=vcs._lock_wait()):
        st = vcs._load_state(root)
        acik = st.get("open") or [] if st else []
        if not acik:
            return []
        kapat: list[dict] = []
        for e in acik:
            if e.get("kind") == "gizli" or not _motor_yazimi(e.get("path") or "") or not e.get("base"):
                continue
            yid = _politika_yonetici(root, tip)
            if not yid or _politika_yonetici(root, e["base"]) != yid:
                continue
            if _yalniz_yonetici_motoru(root, e["base"], tip, e["path"], yid) \
                    and _blob(root, "HEAD", e["path"]) == _blob(root, tip, e["path"]):
                kapat.append(e)
        if not kapat:
            return []
        st["open"] = [e for e in acik if e not in kapat]
        vcs._save_state(root, st)
    return sorted({e["path"] for e in kapat})


def _korunabilir_yollar(root: Path, local: str, tip: str) -> frozenset[str]:
    """Uydu, ana dalı alırken: ana dalın `local`den bu yana değiştirdiği, ama uydunun ondan en son aldığı hâle göre
    DEĞİŞTİRMEDİĞİ yönetici yolları. Bu fark yalnız yöneticinin uydunun önceki değişikliğini almamasıdır (yeni
    içerik yok). Uydu bu yolu bir kez daha değiştirdiyse birleşmede çakışır; o zaman uydunun sürümü korunur ve cihaz
    dalıyla yine öneri olarak gider (yönetici almaz, kaydını tutar). Yönetici yolu gerçekten değiştirdiyse yol
    listede yoktur: çakışma bugünkü gibi birleştirmeyi iptal eder. Uydunun hiç commit etmediği yollar
    (`current/`, `pinned/`) ve doğrulanamayan durum listeye girmez (kapalı başarısızlık)."""
    onceki = _ana_dalin_onceki_ucu(root, local, tip)
    mb = merge_base(root, local, tip)
    if not onceki or not mb:
        return frozenset()
    return frozenset(p for p in _changed(root, mb, tip)
                     if vcs.yonetici_yolu(p) and not vcs.uydu_tutar(p)
                     and _blob(root, tip, p) == _blob(root, onceki, p))


def _yerel_gorunumleri_birak(root: Path, gelen: set[str]) -> list[str]:
    """Uydu: gelen değişikliğin değdiği yerel `current/` görünümlerini bırakır (türetilmiştir, yeniden üretilir).
    Elle yazılan `pinned/` bırakılmaz: çakışırsa senkron durur."""
    porc = vcs._porcelain(root)
    drop = [(xy, p) for xy, p in porc if p.startswith("current/") and p in gelen]
    for xy, p in drop:
        if xy.startswith("?"):
            (Path(root) / p).unlink(missing_ok=True)
        else:
            vcs._git(root, "checkout", "HEAD", "--", f":(literal){p}")
    return [p for _, p in drop]


def _run_dalli(root: Path, now: str, res: dict, cd: dict, *, kontrol: bool, push: bool) -> dict:
    """Dallı senkron. Yönetici: cihaz dallarını denetleyip ana dala birleştirir, ana dalı gönderir. Uydu: ana dalı
    ve öbür cihaz dallarını birleştirir, yalnız kendi `cihaz/<id>` dalını gönderir."""
    from .locking import WaitLock, WriteLock
    rem, branch = res["remote"], res["branch"]
    url = remote_url(root, rem)
    # Tanıtılmamış cihaz (yerel kimlik dosyası yok) eski damgasıyla (`cihaz-` + özet) kendi dalını kullanır: dallı
    # modda ana dala yalnız yönetici yazar, tanıtılmamış cihaz da buna uyar.
    try:
        own = vcs.device_branch(cd["id"])
    except ValueError as e:
        raise SyncError(str(e)) from None
    yonetici = cd["rol"] == vcs.ROL_YONETICI
    res.update({"mod": vcs.MOD_DALLI, "rol": cd["rol"], "cihaz_dali": own})
    with vcs.budget(NETWORK_TIMEOUT):
        try:
            r = _git_net(root, *_fetch_args(rem), timeout=NETWORK_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise SyncError(_timeout_error("fetch", rem)) from None
        except (subprocess.SubprocessError, vcs.Deferred) as e:
            raise SyncError(f"fetch başarısız ({rem}): {type(e).__name__}") from None
    if r.returncode != 0:
        raise SyncError(f"fetch başarısız ({rem}): {_out(r)}")
    local = _head(root)
    if not local:
        raise SyncError("yerel commit yok; önce `bellek commit`")
    hedefler = _hedefler(root, rem, branch)
    bekleyen = [h for h in hedefler if not _is_ancestor(root, h["uc"], local)]
    gelen: set[str] = set()
    for h in bekleyen:
        mb = merge_base(root, local, h["uc"])
        if not mb:
            raise SyncError(f"{rem}/{h['dal']} ile ortak ata yok (ilgisiz geçmiş); senkron reddedildi")
        h["geri"] = _counts(root, local, h["uc"])[1]
        h["dosyalar"] = _changed(root, mb, h["uc"])
        gelen.update(h["dosyalar"])
    res.update({"geri": sum(h["geri"] for h in bekleyen), "gelecek_dosyalar": sorted(gelen),
                "dallar": [{"dal": h["dal"], "geri": h.get("geri", 0)} for h in hedefler]})
    if kontrol:
        res["ok"] = True
        res["yapilacak"] = ("değişiklik yok" if not bekleyen else
                            f"{res['geri']} commit getirilecek ({', '.join(h['dal'] for h in bekleyen)}), "
                            f"{len(gelen)} dosya değişecek")
        return res

    findings: list[dict] = []
    tutulan: list[dict] = []
    yabanci: list[str] = []
    birlesen: list[str] = []
    geri_donen: list[str] = []
    korunan: list[str] = []
    motor_kabul: list[str] = []
    inspect_exc: BaseException | None = None
    with WriteLock(root / ".locks" / "write.lock"):
        kayit = vcs.cihaz_kaydi_tazele(root, now)
        if kayit and kayit.get("yazildi"):
            res["cihaz_kaydi"] = kayit.get("yol")
        res["commit"] = vcs.commit(root, now, "bellek: senkron öncesi değişiklikler")
        if bekleyen and not yonetici:
            birakilan = _yerel_gorunumleri_birak(root, gelen)
            if birakilan:
                res["birakilan_gorunumler"] = birakilan
        porc = vcs._porcelain(root)
        left = list(dict.fromkeys(p for _, p in porc))
        staged = [p for xy, p in porc if xy[:1] not in (" ", "?")]
        if left and (staged or set(left) & gelen):
            raise SyncError(f"bekleyen değişiklikler işlenemedi (commit dışı {len(left)}: {left[:3]}); "
                            "senkron birleştirmeye başlamadı")
        if left:
            res["commit_disi"] = left
        if bekleyen:
            hz = _config_hazards(root)
            if hz:
                raise SyncError(f"depoda senkronun çalıştıracağı yerel git ayarı var: {hz[:5]} — "
                                "kaldır (`git config --unset <anahtar>`); aksi hâlde komut çalışabilir")
        for h in bekleyen:
            with WaitLock(root / ".locks" / "git.lock", timeout=vcs._lock_wait()):
                if _is_ancestor(root, h["uc"], _head(root) or ""):
                    continue  # önceki birleşme bu ucu zaten getirdi
                koru = _korunabilir_yollar(root, _head(root) or "", h["uc"]) \
                    if h["ana"] and not yonetici else frozenset()
                b = _birlestir(root, rem, h, yonetici_yollari_tut=not h["ana"], korunabilir=koru)
                korunan += b["korunan"]
                found: list[dict] = []
                if b["post"] != b["pre"]:
                    try:
                        # Korunan yolun gelen sürümü alınmadı: denetlenecek yeni içerik değildir (tutulan gibi).
                        found = vcs.inspect_range(root, b["mb"], h["uc"], skip=b["tutulan"] + b["korunan"])
                        if h["ana"] and any(f["path"] == vcs.POLICY_FILE for f in found) \
                                and _yalniz_cihazlar(root, b["mb"], h["uc"]):
                            found = [f for f in found if f["path"] != vcs.POLICY_FILE]
                        if h["ana"] and not yonetici and found:
                            found, geri = _alinmayan_geri_donusler(root, b["pre"], h["uc"], found)
                            geri_donen += geri
                            found, motor = _yonetici_motor_guncellemesi(root, b["mb"], h["uc"], found)
                            motor_kabul += motor
                    except BaseException as e:  # noqa: BLE001 — birleşme yine de kaydedilir (B-8)
                        inspect_exc = e
            if b["post"] != b["pre"]:
                vcs.record_integration(root, b["post"], found, {f"{rem}/{h['dal']}": h["uc"]})
                birlesen.append(h["dal"])
            findings += found
            for p in b["tutulan"]:
                tutulan.append({"dal": h["dal"], "yol": p, "uc": h["uc"], "ts": now})
            if inspect_exc is not None:
                raise inspect_exc
            if h["ana"] and yonetici:
                yabanci = _trailers(root, f"{b['mb']}..{h['uc']}")
        res["merge"] = bool(birlesen)
        res["birlesen_dallar"] = birlesen
        # Ana dalla gelen politika rolü değiştirmiş olabilir (yönetici devri): yeniden okunur.
        if yonetici and not vcs.cihaz_durumu(root)["rol"] == vcs.ROL_YONETICI:
            yonetici, yabanci = False, []
            res["rol"] = vcs.ROL_UYDU
            res["rol_degisti"] = "ana dalın politikası başka bir cihazı yönetici gösteriyor; bu cihaz artık uydu"
        if yonetici and birlesen:
            res["gorunumler"] = _gorunumleri_uret(root, now)
        res["indeks"] = _index_catch_up(root, now)
        res["bulgular"] = findings[:20]
        res["bulgu_sayisi"] = len(findings)
        if tutulan:
            res["tutulan_yollar"] = tutulan[:20]
        if geri_donen:
            res["geri_donen_yollar"] = sorted(set(geri_donen))
        if korunan:
            res["korunan_yollar"] = sorted(set(korunan))
        if not yonetici:
            motor_kabul += _acik_motor_bulgularini_kapat(root, _rev(root, f"refs/remotes/{rem}/{branch}") or "")
        if motor_kabul:
            res["yonetici_motor_yollari"] = sorted(set(motor_kabul))
        _dal_kaydet(root, now, yonetici, birlesen, tutulan, [y for y in yabanci if y != cd["id"]])

    hedef = f"refs/heads/{branch}" if yonetici else f"refs/heads/{own}"
    res["gonderim_hedefi"] = hedef[len("refs/heads/"):]
    uzak_uc = _rev(root, f"refs/remotes/{rem}/{res['gonderim_hedefi']}")
    if push:
        if uzak_uc and uzak_uc == _head(root):
            res["push"] = False
            res["gonderim_gereksiz"] = "uzak dal zaten güncel"
        elif not _gonder(root, res, rem, url, now, hedef):
            return res
    else:
        res["push_engellendi"] = PUSH_ENGEL
    res["ok"] = True
    return res


def _gorunumleri_uret(root: Path, now: str) -> dict:
    """Yönetici: birleşmeden sonra `current/` görünümlerini yeniden üretir ve motor commit'iyle işler."""
    from . import views
    try:
        index.ensure(root, now)
        index.catch_up(root, now)
        views.build(root)
        return vcs.commit(root, now, "bellek: görünümler (yönetici)")
    except Exception as e:  # noqa: BLE001 — görünüm türevdir: senkronu düşürmez ama görünür olmalı
        return {"hata": f"{type(e).__name__}: {e}"}


def _dal_kaydet(root: Path, now: str, yonetici: bool, birlesen: list[str], tutulan: list[dict],
                yabanci: list[str]) -> None:
    """Dallı senkronun izi (`senkron-durum.json` → "dallar"): doctor (P3) ve `bellek sync --json` okur."""
    st = load_state(root)
    d = st.get("dallar") if isinstance(st.get("dallar"), dict) else {}
    d["son"] = now
    d["rol"] = vcs.ROL_YONETICI if yonetici else vcs.ROL_UYDU
    if birlesen:
        d["son_birlesme"] = {"ts": now, "dallar": birlesen}
    if tutulan:
        eski = d.get("yonetici_bulgulari") if isinstance(d.get("yonetici_bulgulari"), list) else []
        seen = {(e.get("dal"), e.get("yol"), e.get("uc")) for e in eski if isinstance(e, dict)}
        yeni = [e for e in tutulan if (e["dal"], e["yol"], e["uc"]) not in seen]
        d["yonetici_bulgulari"] = [*eski, *yeni][-DALLI_BULGU_AZAMI:] if yonetici else eski
    if yonetici and yabanci:
        d["ana_dala_yazan"] = {"ts": now, "cihazlar": yabanci}
    try:
        st["dallar"] = d
        save_state(root, st)
    except OSError as e:
        print(f"bellek: senkron durumu yazılamadı: {e}", file=sys.stderr)


def dal_durumu(root: Path) -> dict:
    """Ağa çıkmaz: son dallı senkronun özeti (doctor uyarıları için)."""
    d = load_state(Path(root)).get("dallar")
    return d if isinstance(d, dict) else {}


# ================================================================ otomatik senkron (S-61)
# Onay `policy.json`dadır (korumalı dosya: ajan kendi kendine açamaz, kapatabilir — kapatmak güvenlidir).
# `policy.json` depoyla birlikte gider: bir cihazda onaylanınca kopyalayan her cihaz otomatik senkronlanır.


def _parse(ts) -> datetime | None:
    if not isinstance(ts, str) or not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)  # saat dilimsiz damga UTC sayılır (B-13)


def _age(now: str, ts) -> float:
    """`ts` ile `now` arası saniye; bilinmiyorsa sonsuz (bayat sayılır)."""
    a, b = _parse(ts), _parse(now)
    if not a or not b:
        return float("inf")
    return max(0.0, (b - a).total_seconds())


def durum_yolu(root: Path) -> Path:
    return Path(root) / DURUM_FILE


def load_state(root: Path) -> dict:
    try:
        v = json.loads(durum_yolu(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def save_state(root: Path, st: dict) -> None:
    """Durum dosyası atılabilir: yazılamazsa senkron düşmez (sessiz değil: çağıran stderr'e yazar)."""
    p = durum_yolu(root)
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8", newline="")
    os.replace(tmp, p)


def otomatik_ayar(root: Path) -> dict:
    """`policy.json` → {"otomatik": bool, "uzak": "origin"}. Anahtar YOKSA VARSAYILAN AÇIK (0.95.0: rutin otomasyon
    en baştan açık; gönderim yine yalnız private doğrulanan uzağa, fast-forward). Yalnız açıkça `false` kapatır.
    Okunamayan politika = KAPALI (fail-closed)."""
    from . import gate
    try:
        pol = gate.load_policy_file(root) or {}
    except (OSError, ValueError):
        return {"otomatik": False, "uzak": "origin", "hata": "policy.json okunamadı"}
    v = pol.get(AYAR)
    if not isinstance(v, dict):
        return {"otomatik": True, "uzak": "origin", "varsayilan": True}
    return {"otomatik": v.get("otomatik") is not False,
            "uzak": v.get("uzak") if isinstance(v.get("uzak"), str) and v.get("uzak") else "origin"}


def otomatik_etkin(root: Path) -> bool:
    return otomatik_ayar(root)["otomatik"]


def otomatik_yaz(root: Path, otomatik: bool, uzak: str = "origin") -> dict:
    """Onayı `policy.json`a yazar (atomik). Çağıran commit'i motor komutu olarak atmalı (`_engine_commit`)."""
    from . import gate
    root = Path(root)
    pol = gate.load_policy_file(root)
    if pol is None:
        raise SyncError("policy.json yok (`bellek init` ya da `bellek setup`)")
    old = pol.get(AYAR) if isinstance(pol.get(AYAR), dict) else {}
    pol[AYAR] = {"otomatik": bool(otomatik), "uzak": uzak or "origin"}
    p = root / "policy.json"
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(pol, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="")
    tmp.replace(p)
    return {"onceki": old, "yeni": pol[AYAR]}


_NET_URL = re.compile(r"^(?:https?|ssh|git)://", re.I)
_SCP_URL = re.compile(r"^(?:[^@/:]+@)?([^/:]+):(?!//)(.+)$")  # git@host:yol (git'in kuralı: ilk '/'dan önce ':')
_ANON_PUBLIC_RC = 0
# Kimliksiz okuma reddi: depo herkese açık DEĞİL. Ağ/çözümleme hataları bu listede yok → "bilinmiyor".
_ANON_DENIED = re.compile(r"authentication|could not read username|terminal prompts disabled|\b40[134]\b|"
                          r"not found|does not exist|access denied|permission denied|forbidden|"
                          r"does not appear to be a git repository|unauthorized", re.I)


def is_network_url(url: str | None, nt: bool | None = None) -> bool:
    """Ağ üzerindeki uzak mı (https/http/ssh/git ya da scp biçimi)? Yerel yol ve file:// değildir. Windows'ta
    `C:\\x`, `C:/x`, `\\\\sunucu\\pay` de yereldir (POSIX'te `C:\\x` git için scp biçimli ssh adresidir)."""
    u = (url or "").strip()
    if not u or u.lower().startswith("file://") or u.startswith(("/", "./", "../", "~")):
        return False
    if (os.name == "nt" if nt is None else nt) and _URL_OK_NT.match(u):
        return False
    return bool(_NET_URL.match(u) or _SCP_URL.match(u))


def anon_probe_url(url: str) -> str | None:
    """Kimliksiz okuma denemesinin adresi: ssh/scp/https adresi `https://host/yol` biçimine çevrilir (kullanıcı
    ve ssh portu atılır); git:// olduğu gibi kalır (zaten kimliksiz protokoldür)."""
    u = (url or "").strip()
    m = re.match(r"^(https?|ssh|git)://(?:[^@/]*@)?([^/:]+)(?::(\d+))?(/.*)$", u, re.I)
    if m:
        scheme, host, port, path = m.group(1).lower(), m.group(2), m.group(3), m.group(4)
        if scheme == "git":
            return u if "@" not in u.split("//", 1)[1].split("/", 1)[0] else f"git://{host}{path}"
        keep_port = f":{port}" if port and scheme in ("http", "https") else ""
        return f"{'http' if scheme == 'http' else 'https'}://{host}{keep_port}{path}"
    m = _SCP_URL.match(u)
    if m:
        return f"https://{m.group(1)}/{m.group(2).lstrip('/')}"
    return None


def _anon_env(home: str) -> dict:
    """Kimliksiz okuma denemesi için yalıtılmış git ortamı (kullanıcı kimliği ve global ayarlar kapalı)."""
    env = {k: v for k, v in vcs.clean_environ().items()
           if not k.startswith(("GIT_", "SSH_", "GH_", "GITHUB_", "XDG_CONFIG", "CURL_", "NETRC"))}
    env.update({"HOME": home, "XDG_CONFIG_HOME": home, "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never",
                "GIT_ASKPASS": "", "SSH_ASKPASS": "", "LC_ALL": "C"})
    if os.name == "nt":
        # Windows'ta Git ve libcurl global ayar/_netrc için USERPROFILE okur; HOME tek başına yetmez.
        env["USERPROFILE"] = home
        env.pop("HOMEDRIVE", None)
        env.pop("HOMEPATH", None)
    return env


def anonim_okunur(url: str) -> bool | None:
    """Depo KİMLİKSİZ okunabiliyor mu (= herkese açık)? Platformdan bağımsızdır (GitHub, GitLab, Gitea, kendi
    sunucun). True: herkese açık · False: kimliksiz okuma reddedildi (gizli) · None: karar verilemedi (ağ yok,
    sunucu https sunmuyor...). Kullanıcının kimlik yardımcısı, `.netrc`, global/sistem git ayarı (extraHeader,
    insteadOf) ve parola istemi DEVRE DIŞIDIR: aksi hâlde gizli depo "okunabilir" görünürdü."""
    import tempfile
    probe = anon_probe_url(url)
    if not probe:
        return None
    with tempfile.TemporaryDirectory(prefix="bellek-anon-") as home:
        env = _anon_env(home)
        try:
            r = subprocess.run(["git", "-c", "credential.helper=", "-c", "core.askPass=",
                                "-c", "protocol.allow=never", "-c", "protocol.https.allow=always",
                                "-c", "protocol.http.allow=always", "-c", "protocol.git.allow=always",
                                "ls-remote", "--heads", "--", probe],
                               cwd=home, env=env, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=30,
                               stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            return None
    if r.returncode == _ANON_PUBLIC_RC:
        return True
    return False if _ANON_DENIED.search(r.stderr or "") else None


def _slug_of(url: str) -> str:
    from . import github
    return github.remote_slug(url) or f"url:{mask_url(anon_probe_url(url) or url)}"


def private_dogrulama(root: Path, now: str) -> dict | None:
    """S-125: vault deposunun PRIVATE olduğu son doğrulama kaydından (ağ çağrısı yok) biliniyor mu?

    Kişisel bilgi (mutlak ev yolu, e-posta) taraması yalnız herkese açık olabilecek depoda anlamlıdır; private
    vault'ta her doctor'da binlerce satırlık gürültüdür. Fail-closed: aşağıdakilerin HEPSİ sağlanmazsa None
    (tarama yapılır): ağdaki en az bir uzak var; her uzağın HER getirme ve gönderme adresi aynı depoya çıkıyor;
    o depo için son doğrulama `private: True` ve `senkron_gizlilik_azami_gun` günden yeni. Sır taraması bu
    karardan bağımsızdır (hep yapılır)."""
    c = load_state(root).get("gizlilik")
    if not isinstance(c, dict) or c.get("private") is not True or not c.get("slug"):
        return None
    yas = _age(now, c.get("ts"))
    if yas > C.get("senkron_gizlilik_azami_gun") * 86400:
        return None
    urls: list[str] = []
    for name in list_remotes(root):
        for args in (("remote", "get-url", "--all", name), ("remote", "get-url", "--push", "--all", name)):
            r = vcs._git(root, *args)
            if r.returncode != 0:
                return None
            urls += [u.strip() for u in r.stdout.splitlines() if u.strip()]
    net = [u for u in urls if is_network_url(u)]
    if not net or any(_slug_of(u) != c["slug"] for u in net):
        return None
    return {"slug": c["slug"], "ts": c.get("ts"), "yas_gun": round(yas / 86400, 1)}


def gizlilik_karari(root: Path, url: str | None, now: str) -> dict:
    """Push öncesi gizlilik doğrulaması (önbellekli). `ok` False ise gönderim YAPILMAZ.

    - Yalnız gerçekten yerel adres (yol, file://) "yerel" sayılır. Ağdaki HER uzak denetlenir (S-75, B-5):
      GitHub'da önce API (`private` alanı), ulaşılamazsa ve öteki tüm platformlarda kimliksiz okuma denemesi
      (`anonim_okunur`): okunabiliyorsa depo herkese açıktır, gönderim reddedilir.
    - Doğrulama `senkron_gizlilik_cache_saat` boyunca önbellekte kalır (her push'ta ağ çağrısı yok).
    - Doğrulanamıyorsa (çevrimdışı, gh yok) son BAŞARILI doğrulama `senkron_gizlilik_azami_gun` günü
      geçmediyse izin verilir; aksi hâlde gönderim atlanır."""
    from . import github
    st = load_state(root)
    from . import kasa
    if kasa.motor_deposu_mu(url):  # S-129: motorun kendi deposu herkese açıktır; ağa sorulmadan reddedilir
        return {"ok": False, "nasil": "motor_deposu", "slug": github.remote_slug(url), "private": False,
                "public": True, "motor_deposu": True}
    if not is_network_url(url):
        return {"ok": True, "nasil": "yerel", "slug": None, "private": None}
    gh_slug = github.remote_slug(url)
    slug = gh_slug or f"url:{mask_url(anon_probe_url(url) or url)}"
    c = st.get("gizlilik") if isinstance(st.get("gizlilik"), dict) else {}
    good = c.get("slug") == slug and c.get("private") is True
    yas = _age(now, c.get("ts")) if good else float("inf")
    if good and yas < C.get("senkron_gizlilik_cache_saat") * 3600:
        return {"ok": True, "nasil": "onbellek", "slug": slug, "private": True, "yas_saat": round(yas / 3600, 1)}
    v = None
    yol = "api" if gh_slug else "anonim"
    if gh_slug:
        try:
            v = github.repo_is_private(*gh_slug.split("/", 1))
        except Exception as e:  # noqa: BLE001 — doğrulama arızası push'u DÜŞÜRMEZ, atlar (görünür)
            st["gizlilik_hata"] = f"{type(e).__name__}: {str(e)[:120]}"
    if v is None:
        try:
            anon = anonim_okunur(url)
        except Exception as e:  # noqa: BLE001
            anon = None
            st["gizlilik_hata"] = f"{type(e).__name__}: {str(e)[:120]}"
        if anon is not None:
            v, yol = (not anon), "anonim"
    if v is True:
        st["gizlilik"] = {"slug": slug, "private": True, "ts": now}
        st.pop("gizlilik_hata", None)
        _save_quiet(root, st)
        return {"ok": True, "nasil": yol, "slug": slug, "private": True}
    if v is False:
        st["gizlilik"] = {"slug": slug, "private": False, "ts": now}
        _save_quiet(root, st)
        return {"ok": False, "nasil": yol, "slug": slug, "private": False, "public": True}
    if good and yas < C.get("senkron_gizlilik_azami_gun") * 86400:
        return {"ok": True, "nasil": "eski_onay", "slug": slug, "private": True, "yas_gun": round(yas / 86400, 1)}
    try:
        save_state(root, st)
    except OSError:
        pass
    return {"ok": False, "nasil": "bilinmiyor", "slug": slug, "private": None}


def _save_quiet(root: Path, st: dict) -> None:
    """Durum önbelleği yazılamazsa doğrulama sonucu yine de kullanılır (B-14)."""
    try:
        save_state(root, st)
    except OSError as e:
        print(f"bellek: senkron durumu yazılamadı: {e}", file=sys.stderr)


def record(root: Path, now: str, res: dict | None = None, hata: str | None = None) -> dict:
    """Otomatik senkron sonucunu duruma yazar: ts, ok, çekilen/gönderilen, hata; son 20 kayıt saklanır."""
    st = load_state(root)
    res = res or {}
    ok = bool(res.get("ok")) and not hata
    row = {"ts": now, "ok": ok, "cekilen": int(res.get("geri") or 0),
           "gonderilen": 1 if res.get("push") else 0,
           "hata": (hata or res.get("push_hata") or "")[:300] or None}
    st["son"] = row
    hist = st.get("gecmis") if isinstance(st.get("gecmis"), list) else []
    st["gecmis"] = [*hist, row][-20:]
    st["art_arda_hata"] = 0 if ok else int(st.get("art_arda_hata") or 0) + 1
    if res.get("commit_disi"):
        row["commit_disi"] = list(res["commit_disi"])[:5]
    # Son başarı ayrıca saklanır: geçmiş penceresi (20) yalnız hatayla dolunca süre "bilinmiyor"a düşüyor ve
    # 14 saatlik kesinti "3 gündür" diye yanlış raporlanıyordu (canlı vault, 2026-12-05).
    if ok:
        st["son_basari"] = now
    elif not st.get("son_basari"):
        prev = next((h.get("ts") for h in reversed(hist) if isinstance(h, dict) and h.get("ok")), None)
        if prev:
            st["son_basari"] = prev
    try:
        save_state(root, st)
    except OSError as e:
        print(f"bellek: senkron durumu yazılamadı: {e}", file=sys.stderr)
    return st


def run_auto(root: Path, now: str, remote: str | None = None) -> dict:
    """`bellek sync --otomatik`: push, YALNIZ politika onaylıysa ve uzak deponun private olduğu
    doğrulanabiliyorsa yapılır (TTY şartı yok; onay zaten insandan alınmıştır). Sonuç duruma yazılır."""
    root = Path(root)
    # Aynı vault'ta iki otomatik senkron (kanca + elle, ya da güncelleme duman testi + tur sonu) yarışırsa
    # ikincisinin push'u reddedilip yanlış "HATA" kaydı bırakıyordu (canlıda görüldü). Tek seferde bir tane:
    # kilit meşgulse sessizce atlanır, durum kaydı değişmez.
    from .locking import LockTimeout, WaitLock
    try:
        with WaitLock(root / ".locks" / "senkron-calisma.lock", timeout=0):
            return _run_auto(root, now, remote)
    except LockTimeout:
        return {"ok": True, "atlandi": "başka bir senkron çalışıyor"}


def _run_auto(root: Path, now: str, remote: str | None = None) -> dict:
    ayar = otomatik_ayar(root)
    if not ayar["otomatik"]:
        raise SyncError("otomatik senkron açık değil: `bellek github kur` ya da `bellek senkron otomatik --ac` "
                        "(insan onayı gerekir)")
    rem = resolve_remote(root, remote or ayar["uzak"])
    gz = gizlilik_karari(root, remote_url(root, rem), now)
    if gz.get("motor_deposu"):
        kapat(root, now, "uzak, motorun kendi deposu")
        record(root, now, hata="uzak, bellek motorunun kendi deposu")
        raise SyncError("otomatik senkron kapatıldı: uzak, bellek motorunun kendi (herkese açık) deposunu gösteriyor")
    push = gz["ok"]
    from .locking import LockBusy
    try:
        res = run(root, now, push=push, remote=rem)
    except LockBusy:
        record(root, now, hata="yazma kilidi meşgul")
        raise SyncError("yazma kilidi meşgul (başka bir tur yazıyor); sonraki tetiklemede yeniden denenir") from None
    except SyncError as e:
        record(root, now, hata=str(e))
        raise
    res["gizlilik_dogrulama"] = gz
    if not push:
        res["push_engellendi"] = ("gönderim atlandı: uzak deponun private olduğu doğrulanamadı"
                                  if not gz.get("public") else
                                  "gönderim reddedildi: uzak depo PUBLIC")
        res["ok"] = False
        if gz.get("public"):
            kapat(root, now, "uzak depo PUBLIC")
            res["otomatik_kapatildi"] = "uzak depo public"
    record(root, now, res)
    return res


def kapat(root: Path, now: str, neden: str) -> dict:
    """Otomatik senkronu kapatır ve policy değişikliğini motor commit'iyle işler (kurcalama uyarısı doğmaz)."""
    root = Path(root)
    pre = vcs.guarded_paths(root) if vcs.is_repo(root) else []
    ayar = otomatik_ayar(root)
    otomatik_yaz(root, False, ayar["uzak"])
    if vcs.is_repo(root):
        vcs.commit(root, now, f"bellek: otomatik senkron kapatıldı ({neden})",
                   trusted=vcs.trust_except((vcs.POLICY_FILE,), pre))
    return {"otomatik": False, "neden": neden}


def _sure(sn: float) -> str:
    saat = int(sn // 3600)
    return f"{saat} saattir" if saat < 48 else f"{saat // 24} gündür"


def son_basari(st: dict) -> str | None:
    v = st.get("son_basari")
    if isinstance(v, str) and v:
        return v
    return next((h.get("ts") for h in reversed(st.get("gecmis") or [])
                 if isinstance(h, dict) and h.get("ok")), None)


def kritik(root: Path, now: str | None, st: dict | None = None) -> dict | None:
    """Otomatik senkron art arda eşik kadar düştüyse VE son başarıdan `senkron_kritik_saat` geçtiyse kritik durum
    (doctor HATA, kart dikkat satırı). Ağa ve git'e çıkmaz: kart sıcak yolunda da çağrılır."""
    if not now or not otomatik_ayar(Path(root))["otomatik"]:
        return None
    st = load_state(Path(root)) if st is None else st
    n = int(st.get("art_arda_hata") or 0)
    if n < C.get("senkron_ard_arda_hata"):
        return None
    ok_ts = son_basari(st)
    yas = _age(now, ok_ts) if ok_ts else float("inf")
    if yas < C.get("senkron_kritik_saat") * 3600:
        return None
    son = st.get("son") if isinstance(st.get("son"), dict) else {}
    return {"art_arda_hata": n, "son_basari": ok_ts, "yas_sn": yas, "hata": (son.get("hata") or "-")}


def durum(root: Path, now: str | None = None) -> dict:
    """`bellek status` / `bellek doctor` için özet + uyarılar (ağa çıkmaz). `kritik` doluysa doctor HATA verir."""
    root = Path(root)
    ayar = otomatik_ayar(root)
    st = load_state(root)
    son = st.get("son") if isinstance(st.get("son"), dict) else {}
    warns: list[str] = []
    kr = None
    ok_ts = son_basari(st)
    if ayar["otomatik"]:
        if not list_remotes(root):
            warns.append("otomatik senkron açık ama uzak depo yok (`bellek github kur`)")
        n = int(st.get("art_arda_hata") or 0)
        gecen = _age(now, ok_ts) if ok_ts and now else float("inf")
        ne_zaman = (f"{_sure(gecen)} başarılı senkron yok, son başarı {ok_ts}" if ok_ts and now
                    else "hiç başarılı senkron yok")
        kr = kritik(root, now, st)
        if n >= C.get("senkron_ard_arda_hata"):
            warns.append(f"otomatik senkron art arda {n} kez başarısız ({ne_zaman}): {son.get('hata') or '-'}")
        # Hiç denenmediyse uyarmayız: taze kurulumda ilk senkron oturum başında olur (durum "henüz yok" der).
        elif son and now and (not ok_ts or gecen > C.get("senkron_uyari_gun") * 86400):
            warns.append(f"otomatik senkron açık ama {ne_zaman} (ağ/kimlik/uzak depo?)")
    return {"otomatik": ayar["otomatik"], "uzak": ayar["uzak"], "uzaklar": list_remotes(root),
            "son": son or None, "art_arda_hata": int(st.get("art_arda_hata") or 0), "son_basari": ok_ts,
            "kritik": kr, "gizlilik": st.get("gizlilik"), "uyarilar": warns}


# ---------------------------------------------------------------- kanca tetiklemesi (ayrık süreç)


def kilit_yolu(root: Path) -> Path:
    return Path(root) / ".locks" / "senkron.json"


def kilit_durum(root: Path, now: str) -> dict:
    """Çalışan otomatik senkron var mı? İşaretçi pid'i ölü ya da bayatsa çalışmıyor sayılır."""
    from .locking import _pid_alive
    p = kilit_yolu(root)
    try:
        st = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"calisiyor": False}
    if not isinstance(st, dict):
        return {"calisiyor": False}
    pid = st.get("pid")
    yas = _age(now, st.get("ts"))
    alive = isinstance(pid, int) and _pid_alive(pid) and pid != os.getpid()
    return {"calisiyor": bool(alive and yas < C.get("senkron_kilit_bayat_sn")), "pid": pid, "ts": st.get("ts")}


def kilit_al(root: Path, now: str) -> None:
    try:
        p = kilit_yolu(root)
        p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        p.write_text(json.dumps({"pid": os.getpid(), "ts": now}), encoding="utf-8", newline="")
    except OSError:
        pass


def kilit_birak(root: Path) -> None:
    p = kilit_yolu(root)
    try:
        st = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(st, dict) and st.get("pid") == os.getpid():
            p.unlink()
    except (OSError, ValueError):
        pass


def _launcher() -> list[str]:
    """Ayrık senkron sürecini başlatan komut: vault içindeki başlatıcı varsa o (gömülü motor), yoksa `-m bellek`."""
    import sys as _sys
    p = Path(__file__).resolve().parents[1] / "bin" / "bellek"
    if p.is_file():
        return [_sys.executable, str(p)]
    return [_sys.executable, "-m", "bellek"]


def _merge_abort(root: Path) -> None:
    """Yarım kalmış birleştirmeyi geri alır (kanca bütçesi ortasında dolduysa)."""
    try:
        if subprocess.run(["git", *vcs.SAFE_CFG, "-C", str(root), "rev-parse", "-q", "--verify", "MERGE_HEAD"],
                          env=vcs._env(), capture_output=True, timeout=10).returncode == 0:
            subprocess.run(["git", *vcs.SAFE_CFG, "-C", str(root), "merge", "--abort"], env=vcs._env(),
                           capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        pass


def baslangic_cek(root: Path, now: str) -> dict:
    """S-69: oturum başında, kart kurulmadan ÖNCE, sınırlı süreli çekim. Başka cihazın son turu bu oturumun
    kartında/ilk turunda görünsün diye. Ağ yavaş/yoksa, bütçe yetmezse ya da herhangi bir hata olursa atlanır
    (fail-open): kart eskisi gibi kurulur, arka plan senkronu işi tamamlar. Gönderim YAPMAZ (push arka planda).

    Dönüş: {"cekildi": bool, "neden"?: str, "geri"?: int}."""
    root = Path(root)
    try:
        if not otomatik_etkin(root):
            return {"cekildi": False, "neden": "kapalı"}
        if not list_remotes(root):
            return {"cekildi": False, "neden": "uzak yok"}
        st = load_state(root)
        if _age(now, st.get("son_cekim")) < C.get("senkron_cekim_min_aralik_sn"):
            return {"cekildi": False, "neden": "aralık"}
        st["son_cekim"] = now
        save_state(root, st)
        if kilit_durum(root, now)["calisiyor"]:
            return {"cekildi": False, "neden": "çalışıyor"}
        rem = resolve_remote(root, otomatik_ayar(root)["uzak"])
        branch = _branch(root)
        if not branch:
            return {"cekildi": False, "neden": "dal yok"}
        dalli = vcs.cihaz_durumu(root)["mod"] == vcs.MOD_DALLI
        fetch = _fetch_args(rem) if dalli else ("fetch", "--no-tags", "--prune", rem)
        with vcs.budget(C.get("senkron_baslangic_cekim_sn")):
            r = _git_net(root, *fetch, timeout=C.get("senkron_baslangic_cekim_sn"))
        if r.returncode != 0:
            return {"cekildi": False, "neden": "ağ"}
        local = _head(root)
        if dalli:
            # Ana dal ve öbür cihaz dalları: yönetici kapalıyken de başka cihazın son turu bu kartta görünsün.
            tips = [h["uc"] for h in _hedefler(root, rem, branch)]
        else:
            tip = _rev(root, f"refs/remotes/{rem}/{branch}")
            tips = [tip] if tip else []
        if not tips or not local:
            return {"cekildi": False, "neden": "uzak boş"}
        behind = sum(_counts(root, local, t)[1] for t in tips if not _is_ancestor(root, t, local))
        if behind == 0:
            return {"cekildi": False, "neden": "güncel"}
        left = vcs.remaining()
        if left is not None and left < 1.0:
            return {"cekildi": False, "neden": "bütçe", "geri": behind}
        try:
            run(root, now, push=False, remote=rem)
        except BaseException:
            _merge_abort(root)
            raise
        return {"cekildi": True, "geri": behind}
    except subprocess.TimeoutExpired:
        return {"cekildi": False, "neden": "zaman aşımı"}
    except (subprocess.SubprocessError, vcs.Deferred, SyncError, OSError):
        return {"cekildi": False, "neden": "hata"}


def spawn_auto(root: Path, now: str, popen=None) -> dict:
    """Kancadan ayrık, sessiz bir `bellek sync --otomatik` başlatır. ASLA beklemez/bloklamaz.

    Atlama nedenleri: otomatik kapalı, uzak yok, bir senkron çalışıyor. Son tetiklemeden bu yana
    `senkron_min_aralik_sn` (300) geçmediyse (S-69) tetik KAYBOLMAZ: aralığın dolacağı ana kadar bekleyen tek
    bir ayrık "gecikmeli" süreç başlatılır (kuyruk ucu); o ana dek gelen tüm commit'ler onunla gider.
    Oturum sonu (SessionEnd/SessionIdle) de aralığa UYAR: kasa 5 dakikada birden sık senkronlanmaz.
    Dönüş: {"tetiklendi": bool, "neden"?, "pid"?}."""
    root = Path(root)
    if not otomatik_etkin(root):
        return {"tetiklendi": False, "neden": "kapalı"}
    try:
        if not list_remotes(root):
            return {"tetiklendi": False, "neden": "uzak yok"}
    except (OSError, subprocess.SubprocessError, RuntimeError):
        return {"tetiklendi": False, "neden": "git hatası"}
    st = load_state(root)
    son = st.get("son_tetik") or (st.get("son") or {}).get("ts")
    gecen = _age(now, son)
    aralik = C.get("senkron_min_aralik_sn")
    if kilit_durum(root, now)["calisiyor"]:
        return {"tetiklendi": False, "neden": "çalışıyor"}
    gecikme = 0
    if gecen < aralik:
        gecikme = max(1, int(aralik - gecen) + 1)
    cmd = [*_launcher(), "sync", "--otomatik", "--vault", str(root)]
    if gecikme:
        cmd += ["--gecikme", str(gecikme)]
    try:
        p = (popen or subprocess.Popen)(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, start_new_session=True, close_fds=True,
                                        cwd=str(root))
    except (OSError, subprocess.SubprocessError):
        return {"tetiklendi": False, "neden": "başlatılamadı"}
    try:
        kilit_yolu(root).write_text(json.dumps({"pid": getattr(p, "pid", -1), "ts": now}), encoding="utf-8", newline="")
        if not gecikme:
            st = load_state(root)  # çocuk arada durum yazmış olabilir: bayat kopya onu ezmesin (B-17)
            st["son_tetik"] = now
            save_state(root, st)
    except OSError:
        pass
    r = {"tetiklendi": True, "pid": getattr(p, "pid", None)}
    if gecikme:
        r["gecikmeli"] = gecikme
    return r
