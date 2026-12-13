"""Süresiz onay (S-61): kullanıcı bilgisayardan uzaktayken (telefondan) onay kaybolmasın.

`bellek github kur --bekle` (ve ajan oturumunda masaüstü penceresi varsa kendiliğinden) onay penceresini
AYRIK bir süreçte açar: süreç ajan turunu beklemez, pencere kapanana kadar bekler (`timeout=None`).
"Onayla"ya basılırsa kurulumu KENDİSİ yapar (private depo, doğrulama, gizlilik, ilk gönderim, otomatik
senkron); "Reddet" kaydedilir. Komut ajana hemen döner: "onay bekleniyor".

Durum `.locks/onay.json`dadır (git DIŞI): bir seferde tek istek. Bekleyen süreç ölmüşse (oturum/masaüstü
yeniden başladı) durum `bayat` sayılır ve yeni çağrı pencereyi yeniden açar. Kullanıcı istediği an kendi
terminalinde `./bellek github kur` çalıştırıp anında onaylayabilir (TTY yolu değişmedi).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from . import _io, audit, vcs

STATE = ".locks/onay.json"
LOCK = ".locks/onay-yaz.lock"
DURUMLAR = ("bekliyor", "tamam", "reddedildi", "hata")


class OnayError(RuntimeError):
    """Onay isteği açılamadı/okunamadı."""


# ---------------------------------------------------------------- durum dosyası


def state_path(root: Path) -> Path:
    return Path(root) / STATE


def load(root: Path) -> dict:
    try:
        v = json.loads(state_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return v if isinstance(v, dict) else {}


def save(root: Path, st: dict) -> None:
    p = state_path(root)
    p.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8", newline="")
    _io.replace(tmp, p)


def _pid_alive(pid) -> bool:
    from .locking import _pid_alive as alive
    if isinstance(pid, bool) or not isinstance(pid, int) or not alive(pid):
        return False
    # Zombi (ölmüş ama ebeveyni toplamamış) süreç `kill(pid, 0)` ile canlı görünür: /proc'tan ayıkla.
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        if stat.rpartition(")")[2].split()[:1] == ["Z"]:
            return False
    except OSError:
        pass
    return True


def durum(root: Path) -> dict:
    """{"durum": "yok|bekliyor|bayat|tamam|reddedildi|hata", "pid", "ts", "istek", "sonuc", "hata"}."""
    st = load(root)
    if not st:
        return {"durum": "yok"}
    d = st.get("durum") if st.get("durum") in DURUMLAR else "yok"
    if d == "bekliyor":
        # Yeniden başlatmadan sonra pid başka bir süreç için yeniden kullanılmış olabilir: boot_id farklıysa bayat.
        from .locking import boot_id
        eski_boot = st.get("boot_id")
        if (eski_boot and eski_boot != boot_id()) or not _pid_alive(st.get("pid")):
            d = "bayat"
    return {**st, "durum": d}


def _kilit(root: Path):
    from .locking import WaitLock
    return WaitLock(Path(root) / LOCK, timeout=3.0)


# ---------------------------------------------------------------- istek açma


def launcher() -> list[str]:
    """Ayrık sürecin çalıştıracağı komut öneki: vault içindeki başlatıcı varsa o, yoksa `-m bellek`."""
    p = Path(__file__).resolve().parents[1] / "bin" / "bellek"
    if p.is_file():
        return [sys.executable, str(p)]
    return [sys.executable, "-m", "bellek"]


def _child_cmd(root: Path, istek: dict) -> list[str]:
    return [*launcher(), "onay", "_calistir", "--vault", str(root), "--istek",
            json.dumps(istek, ensure_ascii=False)]


def request(root: Path, now: str, istek: dict, popen=None) -> dict:
    """Onay penceresini ayrık süreçte açar. Bekleyen (canlı) istek varsa YENİSİNİ AÇMAZ: onu bildirir."""
    root = Path(root)
    from .locking import LockTimeout
    try:
        with _kilit(root):
            cur = durum(root)
            if cur["durum"] == "bekliyor":
                return {"bekliyor": True, "yeni": False, "pid": cur.get("pid"), "ts": cur.get("ts"),
                        "istek": cur.get("istek"),
                        "mesaj": "zaten bir onay bekleniyor (masaüstündeki pencere); ikinci pencere açılmadı"}
            cmd = _child_cmd(root, istek)
            from .locking import boot_id
            onceki = load(root)
            # Durum Popen'DEN ÖNCE yazılır: çocuk hemen bitip sonucunu yazarsa ebeveyn onu "bekliyor" ile ezmesin.
            save(root, {"durum": "bekliyor", "pid": None, "ts": now, "istek": istek, "sonuc": None,
                        "hata": None, "boot_id": boot_id()})
            try:
                p = (popen or subprocess.Popen)(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                stderr=subprocess.DEVNULL, start_new_session=True,
                                                close_fds=True, cwd=str(root))
            except (OSError, subprocess.SubprocessError) as e:
                if onceki:
                    save(root, onceki)
                else:
                    state_path(root).unlink(missing_ok=True)
                raise OnayError(f"onay süreci başlatılamadı: {type(e).__name__}") from None
            st = load(root)
            if st.get("durum") == "bekliyor":  # çocuk henüz bitmediyse pid'i işle; bittiyse sonucuna dokunma
                st["pid"] = getattr(p, "pid", -1)
                save(root, st)
            st = {"pid": st.get("pid", getattr(p, "pid", -1))}
            return {"bekliyor": True, "yeni": True, "pid": st["pid"], "ts": now, "istek": istek,
                    "mesaj": "onay bekleniyor (masaüstünde pencere açık; süre sınırı yok)"}
    except LockTimeout:
        return {"bekliyor": True, "yeni": False, "mesaj": "başka bir onay isteği işleniyor"}


# ---------------------------------------------------------------- sonucu işleme


def _commit_policy(root: Path, now: str, mesaj: str) -> dict:
    pre = vcs.guarded_paths(root) if vcs.is_repo(root) else []
    return vcs.commit(root, now, mesaj, trusted=vcs.trust_except((vcs.POLICY_FILE,), pre))


def perform(root: Path, now: str, istek: dict) -> dict:
    """Onaylanan işi yapar (ağ YALNIZ burada: `githubkur.kur`). Hata `OnayError`/KurError olarak yükselir."""
    from . import githubkur, senkron
    eylem = istek.get("eylem")
    if eylem == "github":
        return githubkur.kur(root, now, sahip=istek.get("sahip"), depo=istek.get("depo") or githubkur.VARSAYILAN_DEPO,
                             aciklama=istek.get("aciklama") or "", remote=istek.get("remote") or "origin")
    if eylem == "senkron":
        rem = istek.get("remote") or "origin"
        if not senkron.list_remotes(root):
            raise OnayError("uzak depo yok: önce `bellek github kur`")
        senkron.resolve_remote(root, rem)
        senkron.otomatik_yaz(root, True, rem)
        _commit_policy(root, now, "bellek: otomatik senkron açıldı (kullanıcı onayı)")
        return {"ok": True, "otomatik": True, "uzak": rem}
    raise OnayError(f"bilinmeyen onay eylemi: {eylem!r}")


def _finish(root: Path, now: str, durum_: str, istek: dict, sonuc: dict | None = None,
            hata: str | None = None) -> dict:
    from .locking import LockTimeout
    try:
        with _kilit(root):  # ebeveynin `request` yazımıyla sıralanır (bkz. request)
            st = load(root)
            st.update({"durum": durum_, "bitti": now, "sonuc": sonuc, "hata": (hata or "")[:500] or None,
                       "eylem": istek.get("eylem"), "depo": _slug(istek)})
            try:
                save(root, st)
            except OSError as e:
                print(f"bellek: onay durumu yazılamadı: {e}", file=sys.stderr)
    except LockTimeout:  # kilit alınamadı: yine de sonucu yaz (sessiz kayıp olmasın)
        st = load(root)
        st.update({"durum": durum_, "bitti": now, "sonuc": sonuc, "hata": (hata or "")[:500] or None,
                   "eylem": istek.get("eylem"), "depo": _slug(istek)})
        try:
            save(root, st)
        except OSError as e:
            print(f"bellek: onay durumu yazılamadı: {e}", file=sys.stderr)
    try:
        # Sayaç adı tarihsel olarak github_kur; `eylem` etiketi senkron isteğini ayırt eder.
        audit.count(root, now, "github_kur", sonuc=durum_, eylem=istek.get("eylem") or "-")
    except (OSError, KeyError) as e:
        print(f"bellek: onay sayacı yazılamadı: {e}", file=sys.stderr)
    return st


def _slug(istek: dict) -> str:
    s, d = istek.get("sahip") or "", istek.get("depo") or ""
    return f"{s}/{d}" if s or d else (istek.get("eylem") or "-")


def run_child(root: Path, istek: dict, now: str) -> int:
    """Ayrık sürecin gövdesi: SÜRESİZ pencere → onay → kurulum → sonucu yaz."""
    from . import yetki
    root = Path(root)
    st = load(root)
    st.update({"durum": "bekliyor", "pid": os.getpid(), "ts": st.get("ts") or now, "istek": istek,
               "sonuc": None, "hata": None})
    try:
        save(root, st)
    except OSError:
        pass
    try:
        # Pencere metni ve başlığı istekten ALINMAZ, eylemden yeniden üretilir: gizli `_calistir` alt
        # komutunu doğrudan çağıran ajan, yanıltıcı metinle ("güncelleme onayı") GitHub kurulumuna onay
        # toplayamamalı. Kullanıcının gördüğü şey, yapılacak şeyin kendisidir.
        from .cli import _onay_metin
        if istek.get("eylem") not in ("github", "senkron"):
            raise OnayError(f"bilinmeyen onay eylemi: {istek.get('eylem')!r}")
        baslik = "bellek — GitHub'a private yedek" if istek["eylem"] == "github" else "bellek — otomatik senkron onayı"
        onay = yetki.ask_consent(baslik, _onay_metin(istek), timeout=None,
                                 yok_mesaji="masaüstü penceresi açılamadı", root=root,
                                 baglam={"tur": "onay", "eylem": istek["eylem"], "depo": _slug(istek)})
    except Exception as e:  # noqa: BLE001 — onay alınamadı: hata olarak kaydet, ajana zarar verme
        _finish(root, now, "hata", istek, hata=f"onay alınamadı: {type(e).__name__}: {e}")
        return 1
    if not onay:
        _finish(root, now, "reddedildi", istek)
        return 0
    try:
        sonuc = perform(root, now, istek)
    except Exception as e:  # noqa: BLE001 — kurulum hatası durum dosyasına yazılır (sessiz yutma yok)
        _finish(root, now, "hata", istek, hata=f"{type(e).__name__}: {e}")
        print(f"bellek github: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    _finish(root, now, "tamam", istek, sonuc=sonuc)
    return 0


# ---------------------------------------------------------------- CLI (gizli alt komut)


def build_parser():
    import argparse
    ap = argparse.ArgumentParser(prog="bellek onay")
    ap.add_argument("op", choices=("_calistir",))
    ap.add_argument("--vault", required=True)
    ap.add_argument("--istek", required=True)
    return ap


def main(argv: list[str]) -> int:
    a = build_parser().parse_args(argv)
    from .cli import utcnow
    try:
        istek = json.loads(a.istek)
    except ValueError:
        print("bellek onay: istek çözülemedi", file=sys.stderr)
        return 2
    if not isinstance(istek, dict):
        return 2
    return run_child(Path(a.vault).expanduser(), istek, utcnow())
