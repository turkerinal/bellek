"""Komutların ortak çalışma ortamı: kasa, saat, kullanıcı onayı ve çıktı."""

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from .. import audit, projects, vault


EXIT_REJECTED = 3
EXIT_LOCK = 75


def utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# Varsayılan düzen (0.79.0, S-129): hedef verilmezse vault `~/bellek-vault` (eski kurulumların `~/bellek`'i
# tanınır ve çalışmayı sürdürür), proje çalışma klasörü onun yanındaki `bellek-projects/`. Ad, motorun kaynak
# deposu (`bellek`) ile kişisel kasanın karışmaması içindir. Kod vault'un içine konmaz: vault yalnız hafızadır
# (indeks, git, yedek, gizli bilgi taraması vault'u kapsar; içindeki bir kod deposu bunların hepsini kirletir).
DEFAULT_VAULT_NAME = "bellek-vault"
LEGACY_VAULT_NAME = "bellek"
PROJECTS_DIR_NAME = projects.PROJECTS_DIR_NAME
_config_file = projects._config_file
_read_config = projects._read_config
projects_dir = projects.projects_dir


def _config_vault() -> Path | None:
    v = _read_config().get("vault")
    if v is None or v == "":
        return None
    if not isinstance(v, str):
        raise ValueError(f"config.json: 'vault' metin olmalı ({type(v).__name__} değil)")
    return Path(v).expanduser()


def _find_vault_raw(arg: str | None) -> Path:
    if arg:
        return Path(arg).expanduser().resolve()
    if os.environ.get("BELLEK_VAULT"):
        return Path(os.environ["BELLEK_VAULT"]).expanduser().resolve()
    here = Path.cwd().resolve()
    for p in (here, *here.parents):
        if vault.is_vault(p):
            return p
    cv = _config_vault()
    if cv:
        return cv.resolve()
    raise SystemExit("bellek: vault bulunamadı (--vault, BELLEK_VAULT, ~/.config/bellek/config.json ya da vault içinde çalıştır)")


def find_vault(arg: str | None) -> Path:
    """Kasa yolu. Taşınmış (eski) kasa klasöründe komut çalışmaz: yeni yeri söyleyip durur (S-129)."""
    root = _find_vault_raw(arg)
    from .. import kasa
    t = kasa.tasindi(root)
    if t:
        raise SystemExit(kasa.tasindi_iletisi(root, t))
    return root


def _out(args, obj, text: str | None = None) -> None:
    if getattr(args, "json", False) or text is None:
        print(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(text)


AGENT_ENV = ("CLAUDECODE", "CODEX_SANDBOX", "OPENCODE", "BELLEK_AGENT")


def _agent_env() -> bool:
    return any(os.environ.get(k) for k in AGENT_ENV)


AGENT_PROCS = ("opencode", "claude", "codex", "agy", "gemini", "antigravity", "cursor")


def _agent_ancestor() -> str | None:
    """Süreç ata zincirinde ajan CLI'si var mı (Linux /proc)? Ortamı temizleyip betikten çağıran ajanı da yakalar;
    çift çatallanıp init'e/systemd'ye bağlanan süreç görülmez (best-effort). /proc yoksa None."""
    pid = os.getppid()
    for _ in range(64):
        if pid <= 1:
            return None
        try:
            comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="replace").strip().lower()
            argv0 = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[0].decode("utf-8", "replace")
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        names = (comm, Path(argv0).name.lower())
        if any(n.lstrip(".").startswith(a) for n in names for a in AGENT_PROCS):
            return comm or argv0
        try:
            pid = int(stat.rsplit(")", 1)[1].split()[1])
        except (IndexError, ValueError):
            return None
    return None


def _proc_info(pid: int) -> dict | None:
    """Linux /proc'tan bir sürecin adı, argv0'ı, ebeveyni ve DOLU başlangıç ortamı anahtarları; okunamazsa None."""
    if pid <= 0:
        return None
    try:
        comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="replace").strip()
        argv0 = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")[0].decode("utf-8", "replace")
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        raw = Path(f"/proc/{pid}/environ").read_bytes()
        ppid = int(stat.rsplit(")", 1)[1].split()[1])
    except (OSError, IndexError, ValueError):
        return None
    env = frozenset(k for k, _, v in (e.decode("utf-8", "replace").partition("=") for e in raw.split(b"\0") if e) if v)
    return {"comm": comm, "argv0": argv0, "ppid": ppid, "env": env}


# OpenCode'un ajan bash aracı her kabuğa bunları koyar; kullanıcı kabuğu (`session.shell`: OpenChamber Run düğmesi,
# TUI `!komut`) koymaz (OpenCode sunucusu, ölçüm 2026-12-08).
RUN_AGENT_ENV = tuple(dict.fromkeys(AGENT_ENV + ("AGENT", "AI_AGENT", "OPENCODE_SESSION_ID")))
RUN_PTY = "opencode-pty"


def _proc_names(info: dict) -> tuple[str, ...]:
    return tuple(n.lower().lstrip(".") for n in (info["comm"], Path(info["argv0"]).name) if n)


def _opencode_server_port(server_pid: int) -> list[int]:
    """OpenCode sunucu sürecinin 127.0.0.1/::1 üzerinde dinlediği TCP portları (/proc/<pid>/fd + /proc/net/tcp*)."""
    try:
        inodes = set()
        for f in os.listdir(f"/proc/{server_pid}/fd"):
            try:
                link = os.readlink(f"/proc/{server_pid}/fd/{f}")
            except OSError:
                continue
            if link.startswith("socket:["):
                inodes.add(link[8:-1])
        ports = []
        for fn, local in (("/proc/net/tcp", ("0100007F",)), ("/proc/net/tcp6", ("00000000000000000000000001000000",))):
            try:
                lines = Path(fn).read_text(encoding="ascii", errors="replace").splitlines()[1:]
            except OSError:
                continue
            for line in lines:
                f = line.split()
                if len(f) > 9 and f[3] == "0A" and f[9] in inodes and f[1].split(":")[0] in local:
                    ports.append(int(f[1].split(":")[1], 16))
        return ports
    except OSError:
        return []


def _opencode_shell_record(pid: int, server_pid: int) -> dict | None:
    """OpenCode sunucusunun `pid`'li çalışan kabuk kaydı (`GET /api/shell`, konum başlığıyla); bulunamazsa None.

    Konum tam dizindir: aday dizinler bu kabuğun ve sürecin çalışma dizini, sonra en son güncellenen oturumların
    dizinleri. Parola, kullanıcı kabuğuna OpenCode'un verdiği `OPENCODE_SERVER_PASSWORD`'dür. Her hata None (RET)."""
    import base64
    import urllib.request
    secret = os.environ.get("OPENCODE_SERVER_PASSWORD") or os.environ.get("OPENCODE_PASSWORD")
    if not secret:
        return None
    auth = "Basic " + base64.b64encode(f"opencode:{secret}".encode()).decode()

    def get(port: int, path: str, directory: str | None = None):
        req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"authorization": auth})
        if directory:
            req.add_header("x-opencode-directory", directory)
        with urllib.request.urlopen(req, timeout=3) as r:  # noqa: S310 — yalnız yerel sunucu
            return json.loads(r.read().decode("utf-8"))

    for port in _opencode_server_port(server_pid):
        try:
            dirs = []
            for cand in (f"/proc/{pid}/cwd",):
                try:
                    dirs.append(os.readlink(cand))
                except OSError:
                    pass
            dirs.append(os.getcwd())
            sessions = get(port, "/api/session?limit=50").get("data") or []
            sessions.sort(key=lambda x: -int((x.get("time") or {}).get("updated") or 0))
            dirs += [str((x.get("location") or {}).get("directory") or "") for x in sessions]
            for d in list(dict.fromkeys(x for x in dirs if x))[:20]:
                for rec in get(port, "/api/shell", d).get("data") or []:
                    if rec.get("pid") == pid:
                        return rec
        except (OSError, ValueError, AttributeError, TypeError):
            continue
    return None


def _opencode_user_shell() -> bool:
    """Komut OpenCode'un KULLANICI kabuğundan mı (OpenChamber Run düğmesi / `!komut`) geliyor?

    1) Bu süreçten `opencode-pty` atasına dek hiçbir süreç ajan adı ya da ajan ortam işareti taşımaz ve pty'nin
    ebeveyni OpenCode sunucusudur (ucuz ön eleme). 2) Asıl ayırt edici: pty'nin doğrudan çocuğunun pid'i OpenCode'un
    çalışan kabuk kaydında aranır; ajanın bash aracı kaydı `metadata.callID` taşır, kullanıcı kabuğu taşımaz. Ajan
    `env -u … exec …` ile işaretli kabuğu silse de pid aynı kalır, kayıt değişmez (ölçüm 2026-12-08). Kayıt yoksa RET.
    Sınır: aynı kullanıcı kimliğindeki ajan sunucunun `session.shell`/`shell.create` uç noktasını parolayla kendisi
    çağırırsa ayırt edilemez; kabuk ve Code Mode kapısı bu çağrıyı metinden ayrıca RET eder (en iyi çaba)."""
    if any(os.environ.get(k) for k in RUN_AGENT_ENV):
        return False
    pid, child = os.getppid(), None
    for _ in range(64):
        info = _proc_info(pid) if pid > 1 else None
        if info is None:
            return False
        names = _proc_names(info)
        if any(n.startswith(RUN_PTY) for n in names):
            server_pid = info["ppid"]
            parent = _proc_info(server_pid) if server_pid > 1 else None
            server = parent is not None and any(n.startswith("opencode") and not n.startswith(RUN_PTY)
                                                for n in _proc_names(parent))
            if child is None or not server:
                return False
            rec = _opencode_shell_record(child, server_pid)
            meta = (rec or {}).get("metadata")
            # İzin listesi (ölçüm 2026-12-08): kullanıcı kabuğu tam olarak {sessionID, background: true} taşır, ajan
            # aracı {sessionID, callID}. Bilinmeyen alan (OpenCode sürümü callID'yi yeniden adlandırırsa) RET.
            return bool(rec) and rec.get("pid") == child and not rec.get("toolCall") and isinstance(meta, dict) \
                and set(meta) == {"sessionID", "background"} and meta.get("background") is True
        if any(n.startswith(a) for n in names for a in AGENT_PROCS) or info["env"] & set(RUN_AGENT_ENV):
            return False
        child = pid
        pid = info["ppid"]
    return False


# TTY yolunda ad ile reddedilen ajan CLI'leri. opencode (sunucusu insanın terminal panelinin de atasıdır), cursor ve
# antigravity (insan terminalli editörler) bilerek yok; OpenCode ajanı pty atasından, diğerleri ortam işaretinden yakalanır.
TTY_AGENT_PROCS = ("claude", "codex", "agy", "gemini")


def _agent_env_ancestor() -> bool:
    """Ata zincirinde ajan izi var mı? (a) başlangıç ortamı ajan işareti taşıyan süreç, (b) `opencode-pty` (onun
    altındaki kabuklar TTY'siz kurulur; orada TTY ancak `script` ile sahtedir: ajan `exec` ile işaretli kabuğu silse de
    pty atası kalır), (c) ajan CLI adı (TTY_AGENT_PROCS). /proc okunamazsa (Linux dışı) False: eski TTY davranışı."""
    pid = os.getppid()
    for _ in range(64):
        info = _proc_info(pid) if pid > 1 else None
        if info is None:
            return False
        names = _proc_names(info)
        if info["env"] & set(RUN_AGENT_ENV) or any(n.startswith(RUN_PTY) for n in names) \
                or any(n.startswith(a) for n in names for a in TTY_AGENT_PROCS):
            return True
        pid = info["ppid"]
    return False


def _interactive_human() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty() and not _agent_env() and not _agent_env_ancestor()


def _insan_onayi(root: Path, now: str, baslik: str, metin: str, baglam: dict, yok: str, sayac: str) -> bool:
    """Ajanın istediği işi kullanıcıya sorar (S-167: sohbete yazılan onay kodu, terminal ya da Telegram; düzeyi `duzey` belirler). Hiçbir
    kanal yoksa `yok` yazılır ve RET."""
    from .. import uzakonay, yetki
    try:
        ok = yetki.ask_consent(baslik, metin, timeout=max(yetki.ONAY_TIMEOUT, uzakonay.omur()), root=root, baglam=baglam)
    except yetki.EkranKoduGerekli as e:  # S-167: kod kullanıcının ekranında; ajan kodu isteyip yeniden çalıştırır
        print(f"bellek: {e}", file=sys.stderr)
        return False
    except yetki.YetkiError as e:
        print(f"bellek: {yok} (ajan oturumundan sorulamadı: {e})", file=sys.stderr)
        audit.count(root, now, "gate_blocked", reason=sayac)
        return False
    if not ok:
        print("bellek: kullanıcı onaylamadı; hiçbir şey değişmedi. Başka yoldan deneme.", file=sys.stderr)
    return ok


def _scope(args, root: Path) -> str:
    if getattr(args, "scope", None):
        return args.scope
    return projects.resolve_scope(root, os.getcwd())


def _iste_kasasi(arg: str | None) -> Path:
    """`iste`nin kasası. Düzeyler kasaya göre hesaplanır (korumalı yollar, kullanıcının hesabı): çağıran başka kasa
    gösterebilseydi her düzeyi atlardı. Motor bir kasaya gömülüyse kasa odur; değilse ayar dosyasındaki. Başka kasa
    gösteren `--vault` / `BELLEK_VAULT` RET edilir, çalışma dizinine bakılmaz."""
    motor = Path(__file__).resolve().parents[2]
    kasa = motor.parents[1] if motor.name == "motor" and motor.parent.name == ".bellek" else _config_vault()
    if kasa is None or not vault.is_vault(kasa):
        return find_vault(arg)
    kasa = kasa.resolve()
    for v in (arg, os.environ.get("BELLEK_VAULT")):
        if v and Path(v).expanduser().resolve() != kasa:
            raise ValueError(f"bu komut yalnız kendi kasasıyla çalışır ({kasa}); başka kasa gösterilemez")
    return kasa


def _autocommit(root: Path, now: str, message: str) -> dict:
    from .. import vcs
    return vcs.commit(root, now, message)


def _guard_pre(root: Path) -> list[str]:
    """Motor komutundan ÖNCE şüpheli görünen korumalı yollar: komutun commit'i bunları aklamaz."""
    from .. import vcs
    return vcs.guarded_paths(root) if vcs.is_repo(root) else []


def _engine_commit(root: Path, now: str, message: str, pre: list[str], wrote, seed: bool = True) -> dict:
    """Motor komutunun kendi yazdığı korumalı yolları (`wrote`, komuttan önce şüpheli olanlar hariç)
    commit'e alır. Kendi commit'ini atmayan komutun yazımı tur sonunda kurcalama sayılırdı."""
    from .. import vcs
    return vcs.commit(root, now, message, trusted=vcs.trust_except(wrote, pre), seed=seed)
