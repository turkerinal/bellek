"""İnce CLI: argüman ayrıştırır, kütüphaneyi çağırır, çıktıyı biçimler. İş mantığı YOK.

Çıkış kodları: 0 tamam · 1 hata · 2 kullanım/ön koşul (eksik argüman, reddedilen girdi) · 3 kayıt reddedildi · 75 kilit meşgul.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import ATIF, __version__, _io, audit, doctor, extra, gate, index, inject, night, projects, recall, schema, session, skill, textnorm, vault
from .locking import LockBusy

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
    from . import kasa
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
    """Ajanın istediği işi kullanıcıya sorar (S-144: pencere, terminal ya da Telegram; düzeyi `duzey` belirler). Hiçbir
    kanal yoksa `yok` yazılır ve RET."""
    from . import uzakonay, yetki
    try:
        ok = yetki.ask_consent(baslik, metin, timeout=max(yetki.ONAY_TIMEOUT, uzakonay.omur()), root=root, baglam=baglam)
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


def _do_write(root: Path, drafts: list[vault.Draft], args, results: list | None = None) -> int:
    now = utcnow()
    try:
        res = vault.write_retry(root, drafts, now=now, turn_id=f"cli-{now}", session=getattr(args, "session", "") or "")
    except LockBusy:
        print("bellek: yazma kilidi meşgul (exit 75); tekrar dene", file=sys.stderr)
        return EXIT_LOCK
    if results is not None:
        results.extend(res)
    code = 0
    for r in res:
        if r.status == "rejected":
            code = EXIT_REJECTED
    written = [r.id for r in res if r.status == "written"]
    if written:
        _autocommit(root, now, f"bellek: {args.cmd} {', '.join(written[:5])}" + (f" (+{len(written) - 5})" if len(written) > 5 else ""))
    _out(args, [r.__dict__ for r in res], "\n".join(
        f"{r.status}: {r.id or '-'}" + (f" ({r.reason})" if r.reason else "") +
        (f" · geçersiz kıldı: {', '.join(r.superseded)}" if r.superseded else "") + _similar_note(r) for r in res))
    return code


def _similar_note(r) -> str:
    """Yazılan kayda yakın aktif kayıt uyarısı (S-66). Kayıt yazıldı; karar ajanın."""
    if not getattr(r, "similar", None):
        return ""
    lines = [f"\n  ⚠ benzer aktif kayıt var: {s['id']} (benzerlik {s['jaccard']:.2f}) — {s['text'][:90]}" for s in r.similar]
    return "".join(lines) + ("\n  aynı olgunun güncellemesiyse aynı --entity/--attribute ile yaz ya da `bellek dispute`/`archive` ile eskiyi kapat; "
                             "farklı olguysa bir şey yapma.")


def cmd_init(args) -> int:
    from . import vcs
    if args.path and args.vault:
        p_path = Path(args.path).expanduser().resolve()
        p_vault = Path(args.vault).expanduser().resolve()
        if p_path != p_vault:
            print("bellek: init için yol ve --vault farklı olamaz", file=sys.stderr)
            return 2
        root = p_path
    else:
        root = Path(args.path or args.vault or ".").expanduser().resolve()
    pre = _guard_pre(root)
    pol = root / "policy.json"
    before = pol.read_bytes() if pol.is_file() else None
    vault.init_vault(root)  # eksik varsayılan korumaları politikaya ekler (vault.ensure_policy)
    index.rebuild(root, utcnow())
    if vcs.is_repo(root) and pol.is_file() and pol.read_bytes() != before:
        _engine_commit(root, utcnow(), "bellek: init (politika tamamlandı)", pre, (vcs.POLICY_FILE,))
    if args.default:
        cfg = _config_file()
        data = _read_config()  # diğer anahtarlar (projects…) korunur
        if data.get("vault") and Path(data["vault"]).expanduser().resolve() != root:
            data.pop("projects", None)  # eski vault'a ait proje klasörü yeni vault'un olmasın
        data["vault"] = str(root)
        cfg.parent.mkdir(parents=True, exist_ok=True)
        cfg.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8", newline="")
    print(f"vault hazır: {root}")
    return 0


def cmd_write(args) -> int:
    root = find_vault(args.vault)
    body = args.body or ""
    if args.body_file:
        body = Path(args.body_file).read_text(encoding="utf-8")
    src = {"type": args.source_type, "ref": args.ref, "quote": args.quote}
    extra: dict = {}
    for k in ("state", "due", "pattern", "why_wrong", "reason_code", "action", "target"):
        v = getattr(args, k, None)
        if v:
            extra[k] = v
    if args.applies_to:
        extra["applies_to"] = args.applies_to
    tags = set(args.tag or [])
    topic_tag = None
    if args.topic:
        # Ajan yazımlarının en sık reddi (2026-12-06 ölçümü: 2 haftada 25): `--topic` fact/decision'da. Geçerli bir
        # konu adı o türlerde ETİKET olarak saklanır (aranabilir kalır); not yalnız yazım başarılıysa stderr'e gider.
        # Sığmayan/geçersiz değer eskisi gibi şemaya gider ve şema reddeder (tez-antitez P2).
        if (args.kind not in schema.TOPIC_KINDS and schema.SCOPE_RE.match(args.topic) and len(args.topic) <= 40
                and (args.topic in tags or len(tags) < 12)):
            topic_tag = args.topic
            tags.add(args.topic)
        else:
            extra["topic"] = args.topic
    if tags:
        extra["tags"] = sorted(tags)
    if args.private:
        extra["visibility"] = "private"
    if args.evidence:
        extra["evidence"] = args.evidence
    if args.kind == "task" and "state" not in extra:
        extra["state"] = "open"
    if args.skill_json:
        extra["skill"] = json.loads(Path(args.skill_json).read_text(encoding="utf-8"))
    if args.authored_by == "user":
        # Oturum: önce --session, yoksa --ref içindeki `session:<id>` (eski: `oturum:<id>`); ikisi de yoksa host ortamındaki
        # oturum kimliği, o da yoksa tek etkin oturum (son 30 dk birden çok oturum varsa red: session.pick_session).
        sid = args.session or session.session_from_ref(args.ref)
        ok, why = session.verify_user_quote(root, args.quote, args.text, sid)
        if not ok and _interactive_human():
            ok, why = True, ""
        extra["_user_verified"] = ok
        if why:
            extra["_user_unverified_reason"] = why
    dr = vault.Draft(kind=args.kind, text=args.text, source=src, scope=_scope(args, root), body=body,
                     agent=args.agent, entity=args.entity, attribute=args.attribute,
                     supersedes=args.supersedes or [], authored_by=args.authored_by, extra=extra)
    res: list = []
    code = _do_write(root, [dr], args, res)
    if topic_tag and any(r.status == "written" for r in res):
        print(f"bellek: not: --topic yalnız preference/lesson kaydında konudur; bu {args.kind} kaydında etiket "
              f"(--tag {topic_tag}) olarak saklandı. Proje kapsamı için --scope kullan.", file=sys.stderr)
    return code


def _topic_rows(conn):
    st = index.validity(conn)
    return [r for r in conn.execute("SELECT id, kind, scope, text, topic FROM notes_meta WHERE action IS NULL "
                                    "AND kind IN ('preference', 'lesson') ORDER BY created, id")
            if st.get(r["id"]) == "active"]


def cmd_zincir(args) -> int:
    """S-138 süpersede zincirleri: `zincir` ölçer (salt okunur), `zincir birlestir <baş>` başı aynı içerikle
    yeniden yazıp bütün eski halkaları doğrudan geçersiz kılan planı gösterir; yalnız `--uygula` yazar.
    Hiçbir eski kayıt dosyası değişmez ya da silinmez."""
    from . import zincir
    root = find_vault(args.vault)
    conn = index.connect(root)
    try:
        if args.op != "birlestir":
            res = zincir.chains(conn, threshold=args.esik)
            lines = [f"zincir başı {res['heads']} · elle kenar {res['edges']} · uzunluk dağılımı "
                     + ", ".join(f"{k}:{v}" for k, v in res["length_dist"].items())]
            for d in res["deep"]:
                lines.append(f"  {d['length']:>3}  {d['id']}  ({d['kind']}, {d['state']}, {d['members']} eski halka)")
            if not res["deep"]:
                lines.append(f"  eşik ({res['threshold']}) ve üstü zincir yok")
            if res["collapsed"]:
                lines.append(f"birleşik (tek tarihçe kenarı): {len(res['collapsed'])}")
            if res["cycle"]:
                lines.append(f"döngü: {', '.join(res['cycle'][:10])}")
            if res["deep"]:
                lines.append("tek tarihçe kenarına indirmek için: bellek zincir birlestir <baş> (kuru çalıştırma; --uygula yazar)")
            _out(args, res, "\n".join(lines))
            return 0
        if not args.id:
            print("bellek: kullanım: bellek zincir birlestir <baş-id> [--uygula]", file=sys.stderr)
            return 2
        try:
            head = _resolve_one(root, args.id)
        except Exception as e:  # noqa: BLE001 — kısa kimlik çözülemedi (belirsiz ya da yok): tahmin yok
            print(f"bellek: kimlik çözülemedi: {e}", file=sys.stderr)
            return 1
        pl = zincir.plan(conn, head)
    finally:
        conn.close()
    if "error" in pl:
        if pl.get("already"):
            _out(args, pl, f"değişiklik yok: {pl['error']}")
            return 0
        print(f"bellek: {pl['error']}", file=sys.stderr)
        return 1
    meta, body, _ = vault.read_note(root, head)
    summary = (f"baş: {head} ({pl['kind']}) · uzunluk {pl['length']} → {pl['after']} · "
               f"{len(pl['members'])} eski halka tek tarihçe kenarına iner\n"
               f"yeni kayıt başın metnini, kaynağını ve yazarını birebir taşır; eski kayıt dosyaları değişmez, silinmez")
    if not args.uygula:
        _out(args, pl | {"dry_run": True}, summary + "\n" + "\n".join(f"  geçersiz kılınacak: {m}" for m in pl["supersedes"])
             + "\nkuru çalıştırma: hiçbir şey yazılmadı (uygulamak için --uygula)")
        return 0
    src = {k: meta["source"][k] for k in ("type", "ref", "quote") if meta["source"].get(k)}
    extra = {k: meta[k] for k in zincir.RESTATE_FIELDS if meta.get(k) not in (None, "", [])}
    extra["valid_from"] = meta["valid_from"]
    extra["_zincir_birlestir"] = True
    if meta.get("authored_by") == "user":
        extra["_user_verified"] = True  # metin ve alıntı birebir kopyadır, yeni iddia yoktur (S-98 `konu ata` gibi)
    dr = vault.Draft(kind=meta["kind"], text=meta["text"], source=src, scope=meta["scope"], body=body,
                     agent=meta.get("agent"), entity=meta.get("entity"), attribute=meta.get("attribute"),
                     supersedes=pl["supersedes"], authored_by=meta.get("authored_by") or "agent", extra=extra)
    if not args.json:
        print(summary)
    return _do_write(root, [dr], args)


def cmd_konu(args) -> int:
    """S-98 konu katmanı: `konu` listeler, `konu oner` konusuz kayda konu önerir (yazmaz), `konu ata` atar."""
    from . import inject
    root = find_vault(args.vault)
    if args.op == "ata":
        return _konu_ata(root, args)
    conn = index.connect(root)
    try:
        rows = _topic_rows(conn)
        names = {r["topic"] for r in rows if r["topic"]}
        # Proje takma adları mutlak klasör yollarıdır, konu değildir (öneri `konu ata`da reddedilirdi).
        names |= {pid for (pid,) in conn.execute("SELECT DISTINCT project_id FROM projects")}
        names = {n for n in names if schema.SCOPE_RE.match(n)}
    finally:
        conn.close()
    if args.op is None:
        topics: dict[str, int] = {}
        for r in rows:
            if r["topic"]:
                topics[r["topic"]] = topics.get(r["topic"], 0) + 1
        core = sum(1 for r in rows if not r["topic"])
        _out(args, {"topics": topics, "core": core},
             f"çekirdek (her kartta tam): {core}\n" + ("\n".join(f"{t}: {n}" for t, n in sorted(topics.items()))
                                                     or "(konulu kayıt yok)"))
        return 0
    sug = []
    for r in rows:
        if r["topic"]:
            continue
        # Kapsamı zaten bu konu olan kayıt o kartta tam görünür; önermek gereksiz (S-98).
        hit = [t for t in inject.mentioned_topics(r["text"], names) if not inject.topic_matches(t, r["scope"])]
        if hit:
            # Metinde ilk geçen konu önerilir; birden çoksa hepsi listelenir.
            folded = textnorm.fold_tr(r["text"])
            hit.sort(key=lambda t: folded.find(textnorm.fold_tr(t)))
            sug.append({"id": r["id"], "kind": r["kind"], "topic": hit[0], "also": hit[1:], "text": r["text"]})
    _out(args, sug, "\n".join(f"{x['topic']:<14} {x['id']}  {x['text'][:90]}"
                              + (f"  (ayrıca: {', '.join(x['also'])})" if x["also"] else "") for x in sug)
         or "(öneri yok)")
    return 0


def _konu_ata(root: Path, args) -> int:
    """Kaydı AYNI metin, kaynak ve yazarla yeniden yazar; yalnız `topic` değişir, eskisi geçersiz kılınır.
    Kullanıcının sözü olan kayıt kullanıcının sözü kalır: metin ve alıntı birebir kopyadır, yeni iddia yoktur."""
    if not args.ids or not args.konu:
        print("bellek: kullanım: bellek konu ata <id>... --konu <konu|->", file=sys.stderr)
        return 2
    topic = None if args.konu == "-" else args.konu
    conn = index.connect(root)
    try:
        st = index.validity(conn)
    finally:
        conn.close()
    drafts = []
    for nid in args.ids:
        try:
            meta, body, _ = vault.read_note(root, nid)
        except KeyError:
            print(f"bellek: bilinmeyen kayıt: {nid}", file=sys.stderr)
            return 1
        if meta["kind"] not in schema.TOPIC_KINDS or meta.get("action"):
            print(f"bellek: konu yalnız preference/lesson kaydına atanır: {nid} ({meta['kind']})", file=sys.stderr)
            return 1
        if st.get(nid) != "active":
            print(f"bellek: kayıt etkin değil ({st.get(nid)}): {nid}", file=sys.stderr)
            return 1
        src = {k: meta["source"][k] for k in ("type", "ref", "quote") if meta["source"].get(k)}
        extra = {k: meta[k] for k in ("pattern", "why_wrong", "applies_to", "tags", "visibility", "evidence")
                 if meta.get(k) not in (None, "", [])}
        extra["valid_from"] = meta["valid_from"]
        extra["_konu_ata"] = True
        if topic:
            extra["topic"] = topic
        if meta.get("authored_by") == "user":
            extra["_user_verified"] = True
        drafts.append(vault.Draft(kind=meta["kind"], text=meta["text"], source=src, scope=meta["scope"], body=body,
                                  agent=meta.get("agent"), entity=meta.get("entity"), attribute=meta.get("attribute"),
                                  supersedes=[nid], authored_by=meta.get("authored_by") or "agent", extra=extra))
    return _do_write(root, drafts, args)


def _status_decision(args, action: str) -> int:
    root = find_vault(args.vault)
    conn = index.connect(root)
    try:
        row = conn.execute("SELECT scope FROM notes_meta WHERE id=?", (args.id,)).fetchone()
        state = index.validity(conn).get(args.id)
    finally:
        conn.close()
    if row is None:
        print(f"bellek: bilinmeyen kayıt: {args.id}", file=sys.stderr)
        return 1
    if state == "forgotten":
        # Unutma nihaidir (S-58): dispute/archive/restore hedefi diriltmez. Yeni kayıt yazılabilir.
        print("bellek: kayıt unutulmuş; gizleme nihaidir (S-58). Yeni bir kayıt yaz (`bellek write`) "
              "ya da geçmişten geri alıp `bellek index rebuild` çalıştır", file=sys.stderr)
        return 1
    dr = vault.Draft(kind="decision", text=f"{args.id} için {action}: {args.reason}"[:500],
                     source={"type": "user" if _interactive_human() else "tool",
                             "ref": f"bellek-cli:{action}:{args.id}", "quote": args.reason},
                     scope=row["scope"], authored_by="user" if _interactive_human() else "agent",
                     extra={"action": action, "target": args.id, "reason_code": args.code or action,
                            "_user_verified": _interactive_human()})
    return _do_write(root, [dr], args)


def cmd_forget(args) -> int:
    """`bellek unut` (S-57/S-58): varsayılan GİZLE (yeni forget tombstone'u; authored dosyaya dokunulmaz),
    `--tamamen` yalnız etkileşimli terminalde dosyayı siler ve git geçmişi runbook'unu BASAR (çalıştırmaz)."""
    root = find_vault(args.vault)
    now = utcnow()
    conn = index.connect(root)
    try:
        row = conn.execute("SELECT scope, path, kind, action FROM notes_meta WHERE id=?", (args.id,)).fetchone()
        tomb = conn.execute("SELECT id FROM notes_meta WHERE action='forget' AND target=? "
                            "ORDER BY created DESC, id DESC LIMIT 1", (args.id,)).fetchone()
        st = index.validity(conn).get(args.id)
    finally:
        conn.close()
    if row is None and tomb is None:
        print(f"bellek: bilinmeyen kayıt: {args.id}", file=sys.stderr)
        return 1
    if row is not None and row["action"]:
        print("bellek: durum kararı (tombstone) unutulamaz; unutulacak kaydı hedef göster", file=sys.stderr)
        return 1
    if row is not None and not str(row["path"]).startswith("notes/"):
        print("bellek: yalnız `notes/` altındaki authored kayıt unutulur; serbest belgeyi dosyadan kaldır "
              "(pinned/ ve doc dosyaları serbestçe düzenlenir, S-23)", file=sys.stderr)
        return 1
    human = _interactive_human()
    if args.tamamen and not human:
        # Metni dosyadan ve git geçmişinden silmek geri dönüşsüzdür: yalnız insan terminalinden (--adopt/--onayla çıtası).
        print("bellek: --tamamen yalnız etkileşimli terminalden (kullanıcı) çalışır; ajan oturumundan reddedildi", file=sys.stderr)
        return 1
    forgotten = st == "forgotten" or tomb is not None
    tomb_id = tomb["id"] if tomb else None
    if not forgotten:
        extra = {"action": "forget", "target": args.id, "reason_code": args.code or "forget"}
        if human:
            extra["_user_verified"] = True
        # Tombstone metni ve kaynağı unutulan içeriği TEKRARLAMAZ; `--neden` serbest metni hiç yazılmaz
        # (gerekçe de gizli bilgi taşıyabilir; gerekçe yalnız sürtünme ve insan kararı içindir).
        dr = vault.Draft(kind="decision", text="kayıt unutuldu; metin gizlendi (tombstone)",
                         source={"type": "tool", "ref": f"bellek-cli:unut:{args.id}"},
                         scope=row["scope"], authored_by="user" if human else "agent", extra=extra)
        code = _do_write(root, [dr], args)
        if code != 0:
            return code
        conn = index.connect(root)
        try:
            t = conn.execute("SELECT id FROM notes_meta WHERE action='forget' AND target=? "
                             "ORDER BY created DESC, id DESC LIMIT 1", (args.id,)).fetchone()
            tomb_id = t["id"] if t else None
        finally:
            conn.close()
        print(f"gizlendi: {args.id}" + (f" · tombstone {tomb_id}" if tomb_id else ""))
    else:
        print(f"zaten gizlenmiş: {args.id}" + (f" · tombstone {tomb_id}" if tomb_id else ""))
    if not args.tamamen:
        _refresh_views(root, now)
        print("not: gizleme metni dosyadan, git geçmişinden ve yedeklerden SİLMEZ; tam silme için "
              "`bellek unut <id> --tamamen` (yalnız etkileşimli terminal)")
        return 0
    return _delete_forgotten(root, args.id, now)


def _refresh_views(root: Path, now: str, commit: bool = True) -> dict:
    """`current/` türetilmiş görünümlerini hemen yeniler: unutulan metin orada da kalmasın (S-58).
    `commit=False`: çağıran kendi commit'ine alacak (`unut --tamamen` silmeyle birlikte)."""
    from . import views
    res = views.build(root)
    if commit and (res.get("written") or res.get("removed")):
        _autocommit(root, now, "bellek: unut (görünümler)")
    return res


def _delete_forgotten(root: Path, nid: str, now: str) -> int:
    """`unut --tamamen`: not dosyasını siler, indeksi tazeler, silmeyi motorun commit'iyle işler ve
    git geçmişi runbook'unu BASAR. Dosya zaten yoksa (önceki commit başarısızsa) yalnız commit'i tamamlar."""
    from . import vcs
    conn = index.connect(root)
    try:
        row = conn.execute("SELECT path FROM notes_meta WHERE id=?", (nid,)).fetchone()
    finally:
        conn.close()
    rel = row["path"] if row else None
    if rel is None and vcs.is_repo(root):
        rel = next((p for p in vcs.deleted_notes(root) if Path(p).stem == nid), None)
    p = root / rel if rel else None
    if p is not None and p.is_file():
        p.unlink()
        print(f"silindi: {rel}")
    elif rel is not None:
        print(f"dosya zaten yok: {rel}")
    else:
        # Yol yalnız dosya/git durumundan bilinebilir; ikisi de yoksa kimlikten tahmin etme.
        print(f"silindi: {nid} (dosya zaten yok)")
    index.catch_up(root, now, refresh_sources=False)
    _refresh_views(root, now, commit=False)  # günlük sayfasındaki metin de bu commit'le gitsin
    deleted = tuple(p for p in vcs.deleted_notes(root) if Path(p).stem == nid) if vcs.is_repo(root) else ()
    res = vcs.commit(root, now, f"bellek: unut --tamamen {nid}", deleted=deleted) if vcs.is_repo(root) \
        else {"committed": False, "reason": "disabled"}
    if res.get("committed") or res.get("reason") == "clean":
        print("git: silme işlendi (depo temiz)")
    else:
        print(f"git: silme işlenemedi ({res.get('reason')}); terminalden `bellek unut {nid} --tamamen` ile yeniden dene",
              file=sys.stderr)
    _print_forget_runbook(root, rel or f"notes/<yıl>/<ay>/{nid}.md")
    return 0


def _print_forget_runbook(root: Path, rel: str) -> None:
    """Git geçmişi/uzak depo/yedek temizliği için ÇALIŞTIRILMAYAN adımlar (S-58; shellgate filter-repo'yu
    ajan tarafında kilitli tutar: bu komutlar insanın işidir)."""
    from . import vcs
    branch = "main"
    if vcs.is_repo(root):
        r = vcs._git(root, "rev-parse", "--abbrev-ref", "HEAD")
        b = r.stdout.strip() if r.returncode == 0 else ""
        branch = b if b and b != "HEAD" else branch
    print("""
— tam silme runbook'u (elle; bu komutlar ÇALIŞTIRILMADI) —
1) Git geçmişini yeniden yaz (git-filter-repo gerekir: `pipx install git-filter-repo`):
     git filter-repo --invert-paths --path {rel}
   Aynı metin log/*.jsonl satırlarında da geçiyorsa (özellikle reason/evidence/özet alanları) önce o
   satırları temizle, sonra ilgili günlük dosyalarını da ekle:
     git filter-repo --invert-paths --path {rel} --path log/<tarih>.jsonl
   filter-repo, eski geçmişi .git/filter-repo/ altında yedek olarak bırakır.
2) Özel uzak depoya zorla gönder:
     git push --force --all && git push --force --tags
3) Her diğer cihazda yeniden çek:
     git fetch && git reset --hard origin/{branch}
   UYARI: bu komut o cihazdaki commit edilmemiş yerel değişiklikleri GERİ DÖNDÜRÜLEMEZ biçimde siler;
   önce `git status` ile bak.
4) Yedekler: eski `bellek backup` arşivleri metni hâlâ taşır. Hepsini sil ve yeniden üret (`bellek backup`).
5) Bu makinede `.index` türetilmiş kopyayı taşır: `bellek index rebuild` (recall telemetrisi sıfırlanır).
""".format(rel=rel, branch=branch).rstrip())


def cmd_extra(args) -> int:
    """İsteğe bağlı ek paketler: guncelle | liste | ara | goster | kur (ağ yalnız burada)."""
    root = find_vault(args.vault)
    now = utcnow()
    try:
        if args.op == "guncelle":
            res = extra.guncelle(root, now)
            for w in res["uyarilar"]:
                print(f"bellek extra: {w}", file=sys.stderr)
            _out(args, res["katalog"], f"{len(res['paketler'])} paket · katalog güncellendi ({res['kaynak']})")
            return 0
        if args.op == "liste":
            try:
                k = extra._katalog_gerekli(root, now)
            except extra.ExtraError as e:
                print(f"bellek extra: {e}", file=sys.stderr)
                k = {"paketler": []}
            paketler = k.get("paketler") or []
            lang = extra.dil()
            _out(args, paketler, "\n".join(
                f"{p.get('ad')} ({p.get('surum', '-')}) — {extra.ozet(p, lang)}" for p in paketler)
                or "(paket yok)")
            return 0
        if args.op == "ara":
            words = " ".join(([args.ad] if args.ad else []) + list(args.words or [])).strip()
            if not words:
                print("bellek: kullanım: bellek extra ara <sözcük...>", file=sys.stderr)
                return 2
            k = extra._katalog_gerekli(root, now)
            hits = extra.ara(k.get("paketler") or [], words)
            lang = extra.dil()
            _out(args, hits, "\n".join(
                f"{p.get('ad')} ({p.get('surum', '-')}) — {extra.ozet(p, lang)}" for p in hits)
                or "eşleşen paket yok")
            return 0
        if args.op == "goster":
            if not args.ad:
                print("bellek: kullanım: bellek extra goster <ad>", file=sys.stderr)
                return 2
            k = extra._katalog_gerekli(root, now)
            p = extra.bul(k.get("paketler") or [], args.ad)
            if p is None:
                print(f"bellek: bilinmeyen paket: {args.ad}", file=sys.stderr)
                return 2
            lang = extra.dil()
            ger = p.get("gerekenler") or []
            lines = [f"{p.get('ad')} ({p.get('surum', '-')})", extra.ozet(p, lang), "",
                     extra.aciklama(p, lang), "",
                     "gerekenler: " + (", ".join(ger) if ger else "-"),
                     f"kurulum: {p.get('kurulum') or '-'}",
                     f"kaynak: {k.get('depo') or extra.kaynak()}"]
            _out(args, {**p, "depo": k.get("depo") or extra.kaynak()}, "\n".join(lines))
            return 0
        if args.op == "otomatik":
            from . import extra_oto
            res = extra_oto.calistir(root, now)
            for b in res["basarisiz"]:
                print(f"bellek extra: UYARI: {b.get('ad')}: {b.get('neden')}", file=sys.stderr)
            satir = [f"ek paket güncellemesi: {res['durum']}"]
            satir += [f"- {g['ad']} {g['eski']} → {g['yeni']}" + (f" (servis {g['servis']})" if g["servis"] else "")
                      for g in res["guncellenen"]]
            satir += [f"- atlandı {a['ad']}: {a['neden']}" for a in res["atlanan"]]
            _out(args, res, "\n".join(satir))
            return 1 if res["basarisiz"] else 0
        # kur
        if not args.ad:
            print("bellek: kullanım: bellek extra kur <ad> [--hedef DIR]", file=sys.stderr)
            return 2
        hedef = Path(args.hedef).expanduser() if args.hedef else None
        res = extra.kur(root, args.ad, hedef, guncelle_var=args.guncelle,
                        proj_dir=projects_dir(root), now=now)
        lines = [f"paket kuruldu: {res['hedef']}"]
        if res["kurulum"]:
            lines.append(f"Sonraki adım (ajan): {res['hedef']}/{res['kurulum']} dosyasını oku ve kullanıcının "
                         "onayıyla adımlarını uygula; kullanıcı istemeden kurulum adımı çalıştırma.")
        _out(args, res, "\n".join(lines))
        return 0
    except extra.ExtraError as e:
        print(f"bellek extra: {e}", file=sys.stderr)
        return e.code


def _task_cihaz_tag(args) -> tuple[str | None, int | None]:
    """P4: `--cihaz <ad>` → `cihaz:<ad>` etiketi; geçersiz ad çıkış 2."""
    from . import kisisel
    if not getattr(args, "cihaz", None):
        return None, None
    try:
        return kisisel.cihaz_etiketi(args.cihaz), None
    except ValueError as e:
        print(f"bellek: --cihaz: {e}", file=sys.stderr)
        return None, 2


def cmd_task(args) -> int:
    from . import kisisel  # P4; ortak içe aktarma satırına dokunulmaz (paketler aynı satırı düzenlemesin)
    root = find_vault(args.vault)
    cihaz_tag, rc = _task_cihaz_tag(args)
    if rc is not None:
        return rc
    if args.op == "add":
        extra = {"state": args.state or "open"}
        for k in ("due", "owner"):
            if getattr(args, k):
                extra[k] = getattr(args, k)
        if args.strict:
            extra["contract"] = "strict"
        if cihaz_tag:
            extra["tags"] = [cihaz_tag]
        # Adımlar gövdeye yazma anında girer: sonradan notu elle düzenlemek D14 (yazımdan sonra değişti) hatası verir.
        body = args.body or ""
        if args.body_file:
            body = Path(args.body_file).read_text(encoding="utf-8")
        dr = vault.Draft(kind="task", text=args.text, scope=_scope(args, root), body=body,
                         source={"type": "tool", "ref": f"bellek-cli:task:{utcnow()}"}, extra=extra)
        return _do_write(root, [dr], args)
    if args.op in ("done", "set"):
        conn = index.connect(root)
        try:
            st = index.validity(conn).get(args.id)
        finally:
            conn.close()
        if st == "forgotten":
            print("bellek: kayıt unutulmuş; durum değişikliği gizlemeyi geri alamaz (S-58)", file=sys.stderr)
            return 1
        meta, body, _ = vault.read_note(root, args.id)
        if meta["kind"] != "task":
            print("bellek: kayıt task değil", file=sys.stderr)
            return 1
        state = "done" if args.op == "done" else args.state
        if state not in schema.TASK_STATES:
            print(f"bellek: --state {'|'.join(schema.TASK_STATES)}", file=sys.stderr)
            return 2
        extra = {k: meta[k] for k in ("due", "owner", "contract") if meta.get(k)}
        # P4: cihaza bırakılan iş durum değişince de o cihazda kalır; `--cihaz` hedefi değiştirir.
        old_tags = [t for t in (meta.get("tags") or []) if isinstance(t, str)]
        cihaz_tags = [cihaz_tag] if cihaz_tag else [t for t in old_tags if t.startswith(kisisel.CIHAZ_ONEK)]
        if cihaz_tags:
            extra["tags"] = cihaz_tags
        if args.owner:
            extra["owner"] = args.owner
        if args.due:
            extra["due"] = args.due
        extra["state"] = state
        if args.evidence:
            extra["evidence"] = args.evidence
        dr = vault.Draft(kind="task", text=meta["text"], scope=meta["scope"], body=body,
                         source={"type": "tool", "ref": f"bellek-cli:task-{state}:{args.id}"},
                         supersedes=[args.id], agent=meta.get("agent"), extra=extra)
        return _do_write(root, [dr], args)
    # P4: özel kayıt kapalı cihazda (çok cihazlı mod) private ve kişisel iş listelenmez; `--cihaz` hedefe göre süzer.
    ozel_sql = kisisel.ozel_disi_sql() if kisisel.cihaz_baglami(root).ozel_kapali else ""
    want = cihaz_tag[len(kisisel.CIHAZ_ONEK):] if cihaz_tag else None
    conn = index.connect(root)
    try:
        st = index.validity(conn)
        rows = [r for r in conn.execute("SELECT id, text, due, task_state, scope, owner, visibility, entity, tags "
                                        f"FROM notes_meta WHERE kind='task' {ozel_sql}ORDER BY due, id")
                if st.get(r["id"]) == "active" and (args.all or r["task_state"] not in schema.TASK_CLOSED)
                and (want is None or want in kisisel.cihazlar(kisisel.etiketler(r)))]
    finally:
        conn.close()

    def _cihaz_of(r) -> list[str]:
        return kisisel.cihazlar(kisisel.etiketler(r))

    out_rows = []
    for r in rows:
        d = {k: r[k] for k in ("id", "text", "due", "task_state", "scope", "owner")}
        if _cihaz_of(r):
            d["cihaz"] = _cihaz_of(r)
        out_rows.append(d)
    _out(args, out_rows, "\n".join(
        f"[{r['task_state']}] {r['id']} {r['text']}" + (f" · vade {r['due']}" if r["due"] else "")
        + (f" · {r['owner']}" if r["owner"] else "")
        + (f" · cihaz {', '.join(r['cihaz'])}" if r.get("cihaz") else "")
        for r in map(textnorm.one_line_row, out_rows)) or "(açık iş yok)")
    return 0


def cmd_receipt(args) -> int:
    """Oturum sonucu: kaynak bağlantılı episode (+ isteğe bağlı öğrenim kaydı)."""
    root = find_vault(args.vault)
    summary = Path(args.summary_file).read_text(encoding="utf-8") if args.summary_file else (args.summary or "")
    if not summary.strip():
        print("bellek: --summary ya da --summary-file gerekli", file=sys.stderr)
        return 2
    first = summary.strip().splitlines()[0][:500]
    refs = list(args.ref or [])
    for r in refs:
        if not (root / r).exists() and not Path(r).expanduser().exists():
            print(f"bellek: --ref yok: {r}", file=sys.stderr)
            return 2
    links = [u for u in (args.link or []) if u.startswith(("http://", "https://"))]
    body = summary.strip() + ("\n\n## Kaynaklar\n" + "\n".join(f"- {x}" for x in refs + links) if refs or links else "")
    sess = args.session or "manuel"
    drafts = [vault.Draft(kind="episode", text=first, body=body, scope=_scope(args, root),
                          source={"type": "tool", "ref": f"bellek-receipt:{sess}:{utcnow()}"},
                          extra={"evidence": refs + links} if refs or links else {})]
    if args.learned:
        drafts.append(vault.Draft(kind="fact", text=args.learned[:500], scope=_scope(args, root),
                                  source={"type": "tool", "ref": f"bellek-receipt:{sess}:ogrenim"},
                                  extra={"tags": ["ogrenim"], **({"evidence": refs + links} if refs or links else {})}))
    return _do_write(root, drafts, args)


def cmd_recap(args) -> int:
    from . import views
    root = find_vault(args.vault)
    items = views.recap(root, utcnow(), days=args.days)
    _out(args, items, "\n".join(f"{i['created'][:16].replace('T', ' ')} · {i['kind']}"
                                 + (f"[{i['task_state']}]" if i["task_state"] else "") + f" · {i['text']}"
                                 + ("" if i["state"] == "active" else f" ({i['state']})") for i in items) or "(kayıt yok)")
    return 0


def cmd_views(args) -> int:
    from . import views
    _out(args, views.build(find_vault(args.vault)))
    return 0


def cmd_prefs(args) -> int:
    from . import views
    from .locking import WriteLock
    root = find_vault(args.vault)
    if args.mode or args.short_ids or args.dikkat or args.sistem_kontrol or args.reply_language is not None:
        try:
            with WriteLock(root / ".locks" / "write.lock"):
                d = views.save_prefs(
                    root,
                    args.mode,
                    None if not args.short_ids else args.short_ids == "on",
                    None if not args.dikkat else args.dikkat == "on",
                    None if not args.sistem_kontrol else args.sistem_kontrol == "on",
                    args.reply_language,
                )
        except ValueError as e:
            print(f"bellek: {e}", file=sys.stderr)
            return 2
        except LockBusy:
            print("bellek: yazma kilidi meşgul (exit 75); tekrar dene", file=sys.stderr)
            return EXIT_LOCK
    else:
        d = views.load_prefs(root)
    _out(args, d)
    return 0


def cmd_recall(args) -> int:
    root = find_vault(args.vault)
    index.catch_up(root, utcnow(), refresh_sources=False)
    kinds = tuple(k.strip() for k in args.kinds.split(",") if k.strip()) if args.kinds else None
    bad = [k for k in kinds or () if k not in schema.KINDS]
    if bad:
        print(f"bellek: geçersiz --kinds: {', '.join(bad)} ({'|'.join(schema.KINDS)})", file=sys.stderr)
        return 2
    res = recall.search(root, args.query, scope=_scope(args, root), now=utcnow(), agent=args.agent, isolate=args.isolate,
                        kinds=kinds, limit=args.limit, as_of=args.as_of, explain=args.explain,
                        mode="strict" if args.strict else "explicit", include_private=args.include_private,
                        vector=False if args.no_vector else None)
    d = res.as_dict()
    txt = "\n".join(h.render() for h in res.hits) or f"(boş: {res.reason})"
    txt += f"\n\naday {res.candidates} · dönen {res.returned} · bütçe dışı {res.omitted_budget} · eşik altı {res.omitted_threshold}"
    if args.explain:
        txt += "\n" + json.dumps([h.explain | {"id": h.id} for h in res.hits], ensure_ascii=False, indent=2)
    _out(args, d, txt)
    return 0


def _show_payload(root: Path, nid: str) -> tuple[dict, str]:
    """Tek kaydın `show` çıktısı (json nesnesi, metin). Unutulan kaydın metni/gövdesi/alıntısı GÖSTERİLMEZ.
    Kayıt yoksa KeyError (vault.read_note). Tek ve çoklu `show` bunu kullanır (S-89)."""
    conn = index.connect(root)
    try:
        st = index.validity(conn).get(nid)
        row = conn.execute("SELECT source_status, source_type, path FROM notes_meta WHERE id=?", (nid,)).fetchone()
        # Tamamen silinmiş (S-58) kaydın notes_meta satırı yoktur: unutma tombstone'undan tanınır.
        tomb = conn.execute("SELECT 1 FROM notes_meta WHERE action='forget' AND target=? LIMIT 1", (nid,)).fetchone()
        if st == "forgotten" or (row is None and tomb is not None):
            # Unutulan kaydın metni, gövdesi ve kaynak alıntısı GÖSTERİLMEZ; yalnız kimlik ve karar geçmişi.
            decisions = [dict(r) for r in conn.execute(
                "SELECT id, action, reason_code, created FROM notes_meta WHERE target=? ORDER BY created, id", (nid,))]
            derived = {"state": "forgotten", "path": row["path"] if row else None, "decisions": decisions}
            return ({"id": nid, "forgotten": True, "derived": derived},
                    f"{nid}: unutulmuş — metin gösterilmez (`bellek unut` ile gizlendi)\n"
                    f"— türetilmiş —\n{json.dumps(derived, ensure_ascii=False, indent=2)}")
        by = [r["src"] for r in conn.execute("SELECT src FROM supersedes WHERE dst=?", (nid,))]
        decisions = [dict(r) for r in conn.execute("SELECT id, action, reason_code, created FROM notes_meta WHERE target=? ORDER BY created, id", (nid,))]
    finally:
        conn.close()
    meta, body, p = vault.read_note(root, nid)
    rel = p.relative_to(root).as_posix()
    derived = {"state": st, "source_status": row["source_status"], "confidence": recall.confidence(row["source_type"], row["source_status"]),
               "superseded_by": by, "decisions": decisions, "path": rel}
    if by:
        # S-138: okuma sırasında sona çözme — uzun zincirde doğrudan halefin de geçersiz kılınmış olabileceği
        # için zincirin ucundaki (kimsenin geçersiz kılmadığı) kayıt(lar) ayrıca gösterilir.
        from . import zincir
        conn = index.connect(root)
        try:
            derived["latest"] = zincir.latest(conn, nid)
        finally:
            conn.close()
    return ({"meta": meta, "body": body, "derived": derived},
            f"{rel}\n{json.dumps(meta, ensure_ascii=False, indent=2)}\n\n{body}\n\n— türetilmiş —\n{json.dumps(derived, ensure_ascii=False, indent=2)}")


def _resolve_one(root: Path, q: str) -> str:
    """Kısa kimliği çözer (tam kimliğe dokunmaz). Belirsizse kisaid.AmbiguousId, yoksa KeyError; tahmin yok."""
    from . import kisaid
    if not kisaid.is_short(q):
        return q
    conn = index.connect(root)
    try:
        return kisaid.resolve(conn, q)
    finally:
        conn.close()


def cmd_show(args) -> int:
    from . import constants as C
    from . import kisaid
    root = find_vault(args.vault)
    ids = list(args.id) if isinstance(args.id, list) else [args.id]
    if len(ids) == 1:
        # Tek kimlik: S-89 öncesiyle BİREBİR aynı çıktı ve çıkış kodu (regresyon testi).
        try:
            nid = _resolve_one(root, ids[0])
        except kisaid.AmbiguousId as e:
            print(f"bellek: {e}; daha uzun kısa kimlik ya da tam kimlik ver", file=sys.stderr)
            return 1
        except KeyError as e:
            if not kisaid.is_short(ids[0]):
                raise
            print(f"bellek: bilinmeyen kısa kimlik: {e.args[0]}", file=sys.stderr)
            return 1
        obj, text = _show_payload(root, nid)
        _out(args, obj, text)
        return 0
    limit = C.get("show_max_ids")
    if len(ids) > limit:
        print(f"bellek: show tek çağrıda en çok {limit} kimlik alır ({len(ids)} verildi); hiçbiri gösterilmedi — "
              f"kimlikleri {limit}'arlı gruplara böl", file=sys.stderr)
        return 2
    cap = C.get("show_multi_max_chars")
    results, seen, used, failed, skipped = [], set(), 0, 0, []
    for q in ids:
        try:
            nid = _resolve_one(root, q)
        except kisaid.AmbiguousId as e:
            results.append({"query": q, "error": "ambiguous", "message": f"{e}; daha uzun kısa kimlik ya da tam kimlik ver"})
            failed += 1
            continue
        except KeyError:
            results.append({"query": q, "error": "not_found",
                            "message": f"bilinmeyen kısa kimlik: {q}" if kisaid.is_short(q) else f"bulunamadı: {q}"})
            failed += 1
            continue
        if nid in seen:
            continue  # yinelenen kimlik (tam ya da kısa biçimiyle) bir kez gösterilir
        seen.add(nid)
        try:
            obj, text = _show_payload(root, nid)
        except KeyError:
            results.append({"query": q, "error": "not_found", "message": f"bulunamadı: {q}"})
            failed += 1
            continue
        size = len(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True)) if args.json else len(text)
        if used and used + size > cap:
            # Kayıt yarıda kesilmez: tavanı aşan kayıt bütün atlanır ve adıyla listelenir.
            results.append({"query": q, "id": nid, "skipped": "output_cap"})
            skipped.append(q)
            continue
        used += size
        results.append({"query": q, "id": nid, "result": obj, "_text": text})
    shown = sum(1 for r in results if "result" in r)
    if args.json:
        print(json.dumps([{k: v for k, v in r.items() if k != "_text"} for r in results],
                         ensure_ascii=False, indent=2, sort_keys=True))
    else:
        n = len(results)
        blocks = []
        for i, r in enumerate(results, 1):
            name = r["query"] if r.get("id") in (None, r["query"]) else f"{r['query']} → {r['id']}"
            if "result" in r:
                blocks.append(f"=== [{i}/{n}] {name} ===\n{r['_text']}")
            elif "skipped" in r:
                blocks.append(f"=== [{i}/{n}] {name} === ATLANDI: çıktı tavanı {cap} karakter; tek başına `bellek show {r['query']}`")
            else:
                blocks.append(f"=== [{i}/{n}] {name} === HATA: {r['message']}")
        blocks.append(f"— özet: gösterilen {shown}, hata {failed}, atlanan {len(skipped)} —")
        print("\n\n".join(blocks))
    if failed:
        print(f"bellek: show: {failed} kimlik getirilemedi", file=sys.stderr)
        return 1
    return 0


def _card_ozet(args, root: Path) -> int:
    """S-154: karttaki birleşik kurallar ve asılları; `--ozet-sil <id>` asıl satırlara döner ve yeniden birleştirmez."""
    from . import kartozet
    from .locking import WriteLock
    if args.ozet_sil:
        try:
            nid = _resolve_one(root, args.ozet_sil)
        except (KeyError, ValueError) as e:
            print(f"bellek card: kayıt çözülemedi: {e}", file=sys.stderr)
            return 1
        try:
            with WriteLock(root / ".locks" / "write.lock"):
                ids = kartozet.sil(root, nid)
        except LockBusy:
            print("bellek: yazma kilidi meşgul (exit 75); tekrar dene", file=sys.stderr)
            return EXIT_LOCK
        if not ids:
            print(f"bellek card: bu kaydı içeren özet yok: {args.ozet_sil}", file=sys.stderr)
            return 1
        _out(args, {"silinen": ids}, "özet kaldırıldı; asıl kurallar karta döndü: " + ", ".join(ids))
        return 0
    rows = []
    conn = index.connect(root)
    try:
        for g in kartozet.yukle(root)["gruplar"]:
            asil = []
            for u in g["uyeler"]:
                r = conn.execute("SELECT text, content_hash FROM notes_meta WHERE id=?", (u["id"],)).fetchone()
                asil.append({"id": u["id"], "text": r["text"] if r else None, "guncel": bool(r) and r["content_hash"] == u["hash"]})
            rows.append({"metin": g["metin"], "ts": g.get("ts"), "uyeler": asil})
    finally:
        conn.close()
    _out(args, rows, "\n\n".join(f"ÖZET: {g['metin']}\n" + "\n".join(
        f"  asıl [{u['id']}]{'' if u['guncel'] else ' (değişti: özet kullanılmıyor)'} {u['text'] or '-'}" for u in g["uyeler"])
        for g in rows) or "(özet yok)")
    return 0


def cmd_card(args) -> int:
    root = find_vault(args.vault)
    now = utcnow()
    index.catch_up(root, now)
    if args.ozet or args.ozet_sil:
        return _card_ozet(args, root)
    short = None if not args.short_ids else args.short_ids == "on"
    scope = _scope(args, root)
    card = inject.build_card(root, scope, agent=args.agent, short_ids=short, now=now, record_omitted=not args.breakdown)
    if args.breakdown:
        # S-88: karakter dökümü; kayıt metni basılmaz. Kuyruk karta dahil değildir, ayrıca gösterilir.
        from . import constants as C
        from .hosts import hook as _hook
        b = inject.breakdown(card)
        b["short_ids"] = inject.short_ids_enabled(root) if short is None else short
        b["tail_max_chars"] = inject.max_tail_chars(root)
        b["tail_vault_root_chars"] = max(len(inject.card_tail(root, "x" * 12, scope, str(root), h)) for h in _hook.HOSTS)
        b["hook_output_max_chars"] = C.get("hook_output_max_chars")
        _out(args, b, inject.render_breakdown(b, {
            "kısa kimlik": "açık" if b["short_ids"] else "kapalı",
            "kuyruk (en uzun / vault kökü)": f"{b['tail_max_chars']} / {b['tail_vault_root_chars']}",
            "kanca tavanı": b["hook_output_max_chars"]}))
        return 0
    _out(args, {"text": card.text, "returned": card.returned, "omitted": card.omitted_budget, "sections": card.sections}, card.text)
    return 0


def cmd_index(args) -> int:
    root = find_vault(args.vault)
    now = utcnow()
    if args.op == "rebuild":
        _out(args, index.rebuild(root, now))
    elif args.op == "catch-up":
        _out(args, index.catch_up(root, now))
    else:
        conn = index.connect(root)
        try:
            n = conn.execute("SELECT COUNT(*) FROM notes_meta WHERE kind != 'doc'").fetchone()[0]
            built = conn.execute("SELECT value FROM meta WHERE key=?", (index.BUILT_KEY,)).fetchone()
            last = conn.execute("SELECT MAX(indexed_at) FROM notes_meta").fetchone()[0]
        finally:
            conn.close()
        _out(args, {"notes": n, "built_at": built[0] if built else None, "last_indexed": last, "disk": len(index.note_paths(root))})
    return 0


def cmd_doctor(args) -> int:
    root = find_vault(args.vault)
    if args.adopt:
        return _doctor_adopt(args, root)
    rep = doctor.check(root, utcnow(), fix_safe=args.fix_safe)
    lines = [("TAMAM" if rep.get("ok") else "SORUN") + f" · kayıt {rep['info'].get('notes')} · aktif {rep['info'].get('active')} · belge {rep['info'].get('docs', 0)}"
             + (f" · unutulmuş {rep['info']['forgotten']}" if rep['info'].get('forgotten') else "")]
    den = rep["info"].get("denetle")
    if isinstance(den, dict):
        kayip = f", kanıt kayıp {den['ders_kanit_kayip']}" if den.get("ders_kanit_kayip") else ""
        lines.append(
            f"BİLGİ: denetim · ders kanıtsız {den.get('ders_kanitsiz', 0)}{kayip} · "
            f"karar şüphe {den.get('karar_suphe', 0)} (`bellek ders denetle`, `bellek karar denetle`)"
        )
    from . import otonom
    oto = otonom.ayar(root)
    if oto:
        rep["info"]["otonom"] = oto
        lines.append(f"BİLGİ: otonom mod AÇIK · {otonom.ADLAR[oto]} sorulmadan yapılır (`bellek otonom durum`, "
                     "kapatmak: `bellek otonom kapat`)")
    lines += [f"HATA: {e}" for e in rep["errors"]] + [f"UYARI: {w}" for w in rep["warnings"]]
    _out(args, rep, "\n".join(lines))
    return 0 if rep.get("ok") else 1


def cmd_openchamber(args) -> int:
    """OpenChamber/OpenCode ayarlarının bellek'le uyumu; `--uygula` çakışan araç ayarlarını kapatır ve
    yabancı araçlı küresel skill'leri yasaklar."""
    from . import openchamber, skillscan
    if getattr(args, "oto", False):
        # S-123: oturum başı kancasının ayrık çağrısı — sessiz, önerilen ayarları kurar, kullanıcının değiştirdiğine dokunmaz.
        res = openchamber.oto_kur(now=utcnow())
        if args.json:
            _out(args, res)
        return 0 if res["ok"] else 1
    oto = openchamber.oto_kur(now=utcnow(), zorla=True) if args.uygula else None
    sonuc = None
    sk_sonuc = skillscan.uygula() if args.uygula else None
    d = openchamber.durum()
    kalan = openchamber.bulgular(d)
    sk = skillscan.durum()
    sk_kalan = skillscan.bulgular()
    lines = ["OpenChamber: " + ("ayar dosyası bulundu" if d["kurulu"] else "ayar dosyası yok (kurulu değil ya da hiç açılmadı)"),
             f"sıcak tutma: {d['warming']}" + (f" ({d['warming_minutes']} dk)" if d['warming'] == "session" else "") + f" · otomatik sıkıştırma: {'açık' if d['compaction_auto'] else 'kapalı'} · "
             f"boşluk: {d['compaction_buffer'] or 'varsayılan'} · korunan: {d['compaction_keep_tokens'] or 'varsayılan'}"]
    if d["kurulu"]:
        lines.append("araçlar: " + ", ".join(f"{k}={'açık' if v else 'kapalı'}" for k, v in d["araclar"].items()))
    lines.append(f"skill: {sk['skill_sayisi']} görünüyor, {sk['reklam_yapan']} tanımı tur başına ~{sk['tanim_karakter']} karakter")
    if oto is not None:
        lines.append(openchamber.oto_metin(oto))
        if oto.get("yedekler"):
            lines.append("yedek: " + ", ".join(oto["yedekler"]))
    else:
        ost = openchamber.oto_durum()
        if ost.get("bekleyen"):
            lines.append("BEKLİYOR (OpenChamber açık ve parola korumalı; uygulama kapalıyken yazılır): " + ", ".join(ost["bekleyen"]))
        if ost.get("kullanici"):
            lines.append("sizin değiştirdiğiniz, otomatik kurulum dokunmuyor (önerilene çekmek: --uygula): " + ", ".join(ost["kullanici"]))
    if sonuc is not None:
        if not sonuc["ok"]:
            lines.append(f"UYGULANAMADI: {sonuc['neden']}")
        elif sonuc["degisen"]:
            yedek = f", yedek: {sonuc['yedek']}" if sonuc.get("yedek") else ""
            lines.append(f"uygulandı ({sonuc['yol']}{yedek}): " + ", ".join(f"{k}={'açık' if v else 'kapalı'}" for k, v in sonuc["degisen"].items()))
        else:
            lines.append("uygulanacak değişiklik yok")
    if sk_sonuc is not None:
        if not sk_sonuc["ok"]:
            lines.append(f"UYGULANAMADI (skill): {sk_sonuc['neden']}")
        elif sk_sonuc["degisen"]:
            lines.append("skill yasaklandı (opencode.json): " + ", ".join(sk_sonuc["degisen"]))
    lines += [f"ÖNERİ: {b['anahtar']} → {b['onerilen']} — {b['neden']}" + ("" if b["uygulanir"] else " (elle)") for b in kalan]
    lines += [f"ÖNERİ skill {b['kimlik']}: {b['neden']}" for b in sk_kalan]
    if not kalan and not sk_kalan:
        lines.append("TAMAM: bellek'le çakışan ayar ve yabancı araçlı skill yok")
    _out(args, {"durum": d, "bulgular": kalan, "uygulama": oto, "skill": sk, "skill_bulgular": sk_kalan,
                "skill_uygulama": sk_sonuc, "oto": openchamber.oto_durum()}, "\n".join(lines))
    ok = (oto is None or oto["ok"]) and (sk_sonuc is None or sk_sonuc["ok"])
    return 0 if ok else 1


def cmd_ortak(args) -> int:
    """CLI'lar arası ortak MCP ve skill: eksikleri bildirir; `--uygula` ekler (üzerine yazmaz)."""
    from . import ortak
    try:
        vault = find_vault(getattr(args, "vault", None))
    except (SystemExit, Exception):  # noqa: BLE001 — vault yoksa yalnız küresel kapsam
        vault = None
    if args.uygula:
        res = ortak.uygula(vault=vault)
        satir = ortak.ozet(res)
        sil = _kasa_eski_temizle(vault, yalniz_yeni=True) if vault else None
        if sil:
            # S-131: 0.79/0.80 `update`'inin YENİ motorla çalıştırdığı son adım budur; daha önce taşınmış kasanın
            # bekleyen eski klasörü ilk güncellemede silinsin. Yalnız yeni kasada çalışırken (çağıran süreç eski
            # klasörün motorundan çalışmıyor); taşıma burada yapılmaz.
            from . import kasa
            res["kasa_eski"] = sil
            satir = [*satir, *kasa.silme_ozet(sil)]
        baslik = "ortak MCP/skill: " + (f"{len(res['eklenen'])} eklendi" if res["eklenen"] else "eklenecek bir şey yok")
        _out(args, {k: v for k, v in res.items() if k != "plan"} | {"rapor": res["plan"]["mcp"]["rapor"]},
             "\n".join([baslik, *satir]))
        return 0 if res["ok"] else 1
    d = ortak.durum(vault=vault)
    eksik = len(d["mcp"]["ekle"]) + len(d["skill"]["ekle"]) + len(d["skill"]["sarkan"])
    baslik = "ortak MCP/skill: " + (f"{eksik} eksik (eklemek: bellek ortak --uygula)" if eksik else "TAMAM, CLI'lar eşit")
    _out(args, {"mcp": {k: v for k, v in d["mcp"].items() if k != "ekle"}
                | {"ekle": [{"ad": e["ad"], "host": e["host"], "kaynak": e["kaynak"]} for e in d["mcp"]["ekle"]]},
                "skill": d["skill"]}, "\n".join([baslik, *ortak.ozet(d)]))
    return 0


def _mcp_yardimci(alt: str, argv: list[str]) -> int:
    """`mcp-kopru`: stdio↔HTTP MCP köprüsü (agy); `mcp-baslik`: Claude Code headersHelper. Gizli değer
    `{file:…}`/`{env:…}` başvurusundan her çağrıda okunur; stdout yalnız protokol/JSON taşır."""
    import argparse
    from . import ortak
    ap = argparse.ArgumentParser(prog=f"bellek {alt}")
    if alt == "mcp-kopru":
        ap.add_argument("--url", required=True)
    ap.add_argument("--header", action="append", default=[], help="K=V; V içinde {file:yol} ya da {env:AD} olabilir")
    a = ap.parse_args(argv)
    try:
        h = ortak.basliklar(a.header)
    except (OSError, ValueError) as e:
        print(f"bellek {alt}: başlık çözülemedi ({type(e).__name__})", file=sys.stderr)
        return 1
    if alt == "mcp-baslik":
        print(json.dumps(h))
        return 0
    from . import llm
    if h and not llm.base_guvenli(a.url):  # G-07: gizli başlık düz metin ağa/başka şemaya gitmez
        print(f"bellek {alt}: başlık taşıyan istek için --url https:// olmalı (düz http:// yalnız 127.0.0.1/localhost)",
              file=sys.stderr)
        return 1
    from .edge.mcp_kopru import Kopru
    return Kopru(a.url, h).calis()


def _doctor_adopt(args, root: Path) -> int:
    # Benimseme bir kullanıcı kararıdır: ajanın kabuğu (tty yok / CLAUDECODE) Bash ile bıraktığı notu
    # kendi kendine meşrulaştıramasın (authored_by=user ile aynı çıta).
    if not _interactive_human():
        print("bellek: --adopt yalnız etkileşimli terminalden (kullanıcı) çalışır; ajan oturumundan reddedildi",
              file=sys.stderr)
        return 1
    now = utcnow()
    res = doctor.adopt(root, args.adopt, now)
    if any(r["adopted"] for r in res):
        _autocommit(root, now, f"bellek: benimsendi {' '.join(r['id'] for r in res if r['adopted'])}")
    _out(args, res, "\n".join(f"{'BENİMSENDİ' if r['adopted'] else 'REDDEDİLDİ'} {r['id']}"
                              + ("" if r["adopted"] else f": {r['reason']}") for r in res))
    return 0 if all(r["adopted"] for r in res) else 1


def _night_llm(args, root: Path, now: str) -> int:
    # LLM denetimi ayrı bir adımdır (ağ, model kotası): SessionStart kancasında çalışmaz, zamanlayıcıdan ya da elle.
    import time
    from . import constants as C, doktorbakim, gece, kartbakim, llm
    bakim = bool(getattr(args, "bakim", False))
    try:
        # S-125: art arda düşen halka bu koşuda zincirin sonuna (geçici; sıra ayarı değişmez).
        with llm.cli_call_budget(demote=llm.demoted_links(root, now),
                                 deadline=time.time() + C.get("gece_azami_sure_saat") * 3600) as budget:
            if bakim:
                # Gün içi bakım turu: ağır yinelenme denetimi yok (gecede 2-5 aday ölçüldü; ikinci tur kotayı
                # boşa harcardı); yalnız kart ve doktor bakımı.
                res = {"asked": 0, "archived": [], "errors": [], "skipped": "", "bakim": True}
            else:
                res = night.run_llm(root, now, dry_run=args.dry_run)
                if res["archived"]:
                    _autocommit(root, now, f"bellek: llm denetimi ({now[:10]}): {len(res['archived'])} yinelenen arşivlendi")
            # S-125: doktor bakımına pay ayrılır — kart bakımı ortak bütçeyi tüketip doktoru aç bırakmasın.
            budget.reserve(C.get("doktor_cagri_payi"))
            # S-86: kart bakımı — kartta yer bulamayan kayıtları sohbet modeliyle arşivler ya da proje kapsamına taşır.
            kart = kartbakim.run_card(root, now, dry_run=args.dry_run)
            budget.release()
            res["kart"] = kart
            if kart["archived"] or kart["rescoped"] or kart.get("topics"):
                _autocommit(root, now, f"bellek: kart bakımı ({now[:10]}): {len(kart['archived'])} arşiv, "
                                       f"{len(kart['rescoped'])} proje kapsamına taşındı, "
                                       f"{len(kart.get('topics') or ())} konu atandı")
            # S-120: doctor uyarılarından güvenle düzeltilebilenler (bayat kaynak, pinned Durum).
            dok = doktorbakim.run(root, now, dry_run=args.dry_run)
            res["doktor"] = dok
            dk, dp = dok["kaynak"], dok["pinned"]
            if dk["reanchored"] or dk["archived"] or dk.get("moved") or dp["updated"] or dok["tarih_onarimi"]:
                _autocommit(root, now, f"bellek: doktor bakımı ({now[:10]}): {len(dk['reanchored'])} kaynak yenilendi, "
                                       f"{len(dk.get('moved') or ())} kaynak taşındı, "
                                       f"{len(dk['archived'])} arşiv, {len(dp['updated'])} pinned durum, "
                                       f"{len(dok['tarih_onarimi'])} tarih onarımı")
            if not args.dry_run:
                llm.record_chain_health(root, now, _chain_report(res, kart, dok))
    except Exception as e:  # noqa: BLE001 — zamanlanmış gece koşusu sessizce başarısız olamaz
        err_msg = f"{type(e).__name__}: {str(e)[:120]}"
        audit.count(root, now, "failopen_total", where="night:llm", error=type(e).__name__)
        if not args.dry_run:
            gece.record_run(root, now, ok=False, error=err_msg, bakim=bakim)
        print(f"bellek night --llm: hata: {err_msg}", file=sys.stderr)
        return 1
    ok = True
    if not args.dry_run:
        reasons = []
        if res.get("skipped"):
            reasons.append(res["skipped"])
        if res.get("errors"):
            reasons.append(f"llm hata ({len(res['errors'])}): {res['errors'][0].get('reason', '')}")
        if kart.get("skipped"):
            reasons.append(kart["skipped"])
        if kart.get("errors"):
            reasons.append(f"kart hata ({len(kart['errors'])}): {kart['errors'][0].get('reason', '')}")
        derr = dok["kaynak"]["errors"] + dok["pinned"]["errors"]
        if dok.get("skipped"):
            reasons.append(dok["skipped"])
        if derr:
            reasons.append(f"doktor bakımı hata ({len(derr)}): {derr[0].get('reason', '')}")
        ok = not reasons
        err_msg = "; ".join(reasons)[:200]
        if not ok:
            audit.count(root, now, "failopen_total", where="night:llm", reason=err_msg[:120])
        gece.record_run(root, now, ok=ok, error=err_msg, bakim=bakim, detail={
            "llm_asked": res.get("asked", 0),
            "llm_archived": len(res.get("archived") or ()),
            "llm_errors": len(res.get("errors") or ()),
            "kart_asked": kart.get("asked", 0),
            "kart_archived": len(kart.get("archived") or ()),
            "kart_rescoped": len(kart.get("rescoped") or ()),
            "kart_konu": len(kart.get("topics") or ()),
            "kart_ozet": len(kart.get("ozet") or ()), "kart_ozet_takilan": len(kart.get("ozet_takilan") or ()),
            "kart_oneri": (kart.get("oneri") or [])[:5],
            "kart_errors": len(kart.get("errors") or ()),
            "doktor_kaynak": len(dok["kaynak"]["reanchored"]) + len(dok["kaynak"]["archived"])
            + len(dok["kaynak"].get("moved") or ()),
            "doktor_pinned": len(dok["pinned"]["updated"]),
            "doktor_capped": bool(dok.get("capped")),
            "doktor_baski": dok.get("baski"),
            "doktor_kalan": doktorbakim.remaining_warnings(root, now)[:12],
            "doktor_kalan_ts": utcnow(),
            **_chain_detail(res, kart, dok),
        })
    _out(args, res)
    return 0 if ok else 1


def cmd_night(args) -> int:
    if getattr(args, "env_file", None):
        from . import gece
        try:
            os.environ.update(gece.load_env_file(Path(args.env_file)))
        except (OSError, gece.GeceError) as e:
            print(f"bellek night: --env-file okunamadı: {e}", file=sys.stderr)
            return 2
    root = find_vault(args.vault)
    now = utcnow()
    # Çok cihazlı kasa (P3): tekil işler yalnız yönetici cihazda. Uydu turu atlar, nedenini söyler ve (LLM turunda)
    # gece/bakım durumuna yazar; zamanlayıcı hata saymaz. Yönetici seçilmemişse bugünkü gibi. Yazmayan
    # `night --dry-run` her cihazda çalışır.
    if getattr(args, "llm", False) or not args.dry_run:
        from . import tekil
        bakim = bool(getattr(args, "bakim", False))
        tk = tekil.karar(root, "bakim" if bakim else "gece" if getattr(args, "llm", False) else "night", now)
        if not tk["izin"]:
            if getattr(args, "llm", False) and not args.dry_run:
                from . import gece
                gece.record_skip(root, now, bakim=bakim, reason=tk["neden"])
            print(f"bellek night: atlandı — {tk['neden']}", file=sys.stderr)
            _out(args, {"atlandi": True, "rol": tk["rol"], "neden": tk["neden"]})
            return 0
    if getattr(args, "llm", False):
        if args.dry_run:
            return _night_llm(args, root, now)
        # S-126: gece (03:30) ve gün içi bakım (15:30) turları aynı anda koşmaz. Bütçe 5 katına çıkınca bir tur
        # saatlerce sürebilir; ikisi aynı kayıtları aynı anda yeniden yazardı. Kilit doluysa bu tur ATLANIR
        # (hata değil, görünür): öteki tur zaten çalışıyor.
        from . import gece
        from .locking import WriteLock
        lk = WriteLock(root / ".locks" / "gece-llm.lock")
        try:
            lk.__enter__()
        except LockBusy:  # yalnız kilit alınamayınca; turun içindeki LockBusy bu bloğa düşmez
            bakim = bool(getattr(args, "bakim", False))
            gece.record_skip(root, now, bakim=bakim, reason="öteki LLM turu sürüyor (kilit: .locks/gece-llm.lock)")
            print("bellek night --llm: atlandı — öteki LLM turu sürüyor", file=sys.stderr)
            _out(args, {"atlandi": True, "bakim": bakim})
            return 0
        try:
            return _night_llm(args, root, now)
        finally:
            lk.__exit__(None, None, None)
    res = night.run(root, now, dry_run=args.dry_run)
    if not args.dry_run:
        _autocommit(root, now, f"bellek: gece turu ({now[:10]})")
        if (o := _ortak_oto(root, now)):
            res["ortak"] = o
    _out(args, res)
    return 0


def _ortak_oto(root: Path, now: str) -> str:
    """Kullanıcının eklediği MCP/skill'i öteki CLI'lara ekler (setup/update/gece). Arıza işi bozmaz ama sessiz
    kalmaz: sayaçta failopen olarak görünür, doctor gösterir. Kapatmak: BELLEK_ORTAK=0."""
    if os.environ.get("BELLEK_ORTAK", "").strip() == "0":
        return ""
    from . import ortak
    try:
        r = ortak.uygula(vault=root)
    except Exception as e:  # noqa: BLE001 — ayar eşitleme güncellemeyi/gece turunu düşürmez
        audit.count(root, now, "failopen_total", where="ortak", error=type(e).__name__)
        return f"ortak MCP/skill: atlandı ({type(e).__name__})"
    if r["hatalar"]:
        audit.count(root, now, "failopen_total", where="ortak", reason=r["hatalar"][0][:120])
    if not r["eklenen"] and not r["hatalar"]:
        return ""
    return f"ortak MCP/skill: {len(r['eklenen'])} eklendi" + (f", {len(r['hatalar'])} HATA: {r['hatalar'][0]}" if r["hatalar"] else "")


def doktorbakim_kalan(root: Path, now: str) -> list[str]:
    from . import doktorbakim
    return doktorbakim.remaining_warnings(root, now)[:12]


def _chain_report(*steps: dict) -> dict:
    """Koşunun birleşik zincir raporu (halka sağlığı kaydı için): son çalışan halka, tüm düşüşler."""
    out: dict = {"halka": "", "dusen": []}
    for st in steps:
        rep = (st or {}).get("llm") or {}
        if rep.get("halka"):
            out["halka"] = rep["halka"]
        out["dusen"] += [d for d in rep.get("dusen") or () if d not in out["dusen"]]
    return out


def _chain_detail(*steps: dict) -> dict:
    """Gece durumuna: son çalışan halka ve düşen halkalar (adımlar aynı zincir durumunu paylaşır; en son adımın
    raporu en günceldir)."""
    out = {}
    for st in steps:
        rep = st.get("llm") or {}
        if rep.get("halka"):
            out["halka"] = rep["halka"]
        if rep.get("dusen"):
            out["dusen"] = list(dict.fromkeys(rep["dusen"]))[:10]
    return out


def _gece_ozet_model(args) -> int:
    """S-156: kart özetinin modeli; `cli:model` seçer (deneme çağrısı geçerse), `-` gece arka ucuna döner."""
    from . import gece, llm
    p = llm._ozet_model_path()
    try:
        if args.deger == "-":
            p.unlink(missing_ok=True)
        elif args.deger:
            m = llm.ozet_model_coz(args.deger)
            cfg = llm.ozet_config(llm.Config(cli=m["cli"], timeout=120.0), m)
            if llm.chat_json(cfg, 'YALNIZ şu JSON nesnesini döndür: {"tamam": true}').get("tamam") is not True:
                raise llm.LLMUnavailable("deneme çağrısı beklenen yanıtı vermedi")
            gece._write_private(p, json.dumps(m, ensure_ascii=False) + "\n")
            if m["cli"] == "agy":
                print("dikkat: Google, agy'nin başka araçlarca çağrılmasını tüketici planlarında desteklemiyor; "
                      "kendiliğinden çalışması hesabınızı riske atabilir. Kapatmak: bellek gece ozet-model -",
                      file=sys.stderr)
        m = llm.ozet_modeli()
    except (llm.LLMUnavailable, RuntimeError, ValueError, OSError) as e:
        print(f"bellek gece ozet-model: {e}; ayar değişmedi", file=sys.stderr)
        return 1
    ad = llm._link_label(m["cli"], m["model"]) if m else None
    _out(args, {"ozet_model": ad}, f"kart özeti modeli: {ad or 'gece arka ucuyla aynı'}")
    return 0


def cmd_gece(args) -> int:
    """`bellek gece kur|durum|kaldir|bakim`: zamanlanmış gece LLM denetimi (S-67, S-107)."""
    from . import gece
    now = utcnow()
    try:
        root = find_vault(args.vault)
    except SystemExit:
        if args.op == "kur":
            raise
        root = None
    if args.op == "durum":
        d = gece.status(root)
        lines = [f"gece LLM denetimi: {'AÇIK' if d['enabled'] else 'kapalı'}"]
        if (d.get("tekil") or {}).get("rol") == "uydu":
            lines.append(f"  {d['tekil']['neden']}")
        if d["enabled"]:
            if d.get("zincir"):
                lines.append("  yedek zinciri (sırayla denenir): "
                             + " → ".join(f"{i}. {x}" for i, x in enumerate(d["zincir"], 1)))
            elif d.get("backend") == "cli":
                lines.append(f"  arka uç: cli ({d['cli']}) · model: {d['model'] or 'CLI varsayılanı'}")
            else:
                lines.append(f"  arka uç: uç nokta ({d['base_host']}) · model: {d['model'] or 'varsayılan (llm.py)'}")
            sch = f"systemd ({d['saat']})" if d["scheduler"] == "systemd" else f"yok (elle · {d['saat']})"
            lines.append(f"  zamanlayıcı: {sch} · sonraki çalışma: {d['next_run'] or '-'}")
            if d.get("bakim_saat"):
                lines.append(f"  gün içi bakım turu (kart + doktor): systemd ({d['bakim_saat']}) · sonraki çalışma: "
                             f"{d.get('bakim_next_run') or '-'}")
            from . import llm as _llm
            try:
                oz = _llm.ozet_modeli()
                d["ozet_model"] = _llm._link_label(oz["cli"], oz["model"]) if oz else None
            except _llm.LLMUnavailable as e:
                d["ozet_model"] = f"HATA: {e}"
            if d["ozet_model"]:
                lines.append(f"  kart özeti modeli: {d['ozet_model']}")
            if root is not None:
                dem = _llm.demoted_links(root, now)
                if dem:
                    lines.append(f"  geçici olarak zincirin sonunda (art arda düştü): {', '.join(dem)}")
        last = d.get("last_run")
        bk = d.get("bakim_last_run")
        for label, run in (("son gece turu", last), ("son bakım turu", bk)):
            if not run:
                continue
            if (sa := run.get("son_atlama")):
                lines.append(f"  {label} atlandı: {sa.get('ts')} · {sa.get('neden')}")
            if not run.get("ts"):
                continue
            if run.get("ok"):
                lines.append(f"  {label}: {run.get('ts')} · tamam (arşiv {run.get('llm_archived', 0) + run.get('kart_archived', 0)}, "
                             f"taşınan {run.get('kart_rescoped', 0)}, konu {run.get('kart_konu', 0)})")
            else:
                lines.append(f"  {label}: {run.get('ts')} · HATA ({run.get('error') or 'bilinmiyor'})")
            if run.get("doktor_kaynak") or run.get("doktor_pinned"):
                lines.append(f"    doktor bakımı: {run.get('doktor_kaynak', 0)} kaynak düzeltildi, "
                             f"{run.get('doktor_pinned', 0)} pinned durum yenilendi")
            for o in (run.get("kart_oneri") or [])[:3]:
                lines.append(f"    kart önerisi (uygulanmadı): {o}")
        # Kalan uyarılar: en yeni turun anlık görüntüsü, ölçüm zamanıyla; `--tazele` doctor'u şimdi çalıştırır.
        snap = max((r for r in (last, bk) if r), key=lambda r: str(r.get("doktor_kalan_ts") or r.get("ts") or ""),
                   default=None)
        if getattr(args, "tazele", False) and root is not None:
            kalan, olcum = doktorbakim_kalan(root, now), f"{now} · şimdi ölçüldü"
        elif snap:
            kalan = snap.get("doktor_kalan") or []
            olcum = f"{snap.get('doktor_kalan_ts') or snap.get('ts')} · güncel için `bellek gece durum --tazele`"
        else:
            kalan, olcum = [], ""
        if snap or getattr(args, "tazele", False):
            lines.append(f"  kalan uyarılar (ölçüm: {olcum}): {len(kalan) or 'yok'}")
            for w in kalan[:6]:
                lines.append(f"    elle kalan uyarı: {w}")
            d["kalan"] = {"olcum": olcum, "uyarilar": kalan}
        if last:
            if last.get("halka"):
                lines.append(f"  son çalışan halka: {last['halka']}")
            for f in (last.get("dusen") or [])[:5]:
                lines.append(f"  düşen halka: {f}")
        elif d["enabled"]:
            lines.append("  son sonuç: henüz yok")
        _out(args, d, "\n".join(lines))
        return 0
    if args.op == "ozet-model":
        return _gece_ozet_model(args)
    if args.op == "bakim":
        # S-125: yalnız gün içi bakım turunu kur/kaldır (gece kurulumuna, zincire ve deneme çağrılarına dokunmaz).
        cfg = gece.load_config()
        if getattr(args, "kapat", False):
            rem = gece.uninstall_bakim()
            _out(args, {"removed": rem}, "kaldırıldı:\n" + "\n".join(rem) if rem else "bakım turu kurulu değil")
            return 0
        if not cfg or not cfg.get("env_file") or root is None:
            print("bellek gece bakim: önce `bellek gece kur` (gece LLM denetimi kapalı)", file=sys.stderr)
            return 2
        warns: list[str] = []
        saat = args.saat if args.saat != "03:30" else gece.bakim_saat(cfg.get("saat") or "03:30")
        try:
            got = gece.install_bakim(root, Path(cfg["env_file"]), gece.validate_saat(saat), warns)
        except gece.GeceError as e:
            print(f"bellek gece bakim: {e}", file=sys.stderr)
            return 2
        _out(args, {"bakim_saat": got, "warnings": warns},
             (f"gün içi bakım turu kuruldu: {got} (kart + doktor bakımı)" if got else "kurulamadı")
             + "".join(f"\nuyarı: {w}" for w in warns))
        return 0 if got else 1
    if args.op == "kaldir":
        res = gece.uninstall(root, now=now)
        rem = res["removed"]
        _out(args, res, "kaldırıldı:\n" + "\n".join(rem) if rem else "kurulu değil")
        return 0
    try:
        res = gece.install(
            root, base=args.base, cli=args.cli, model=args.model, key_env=args.key_env,
            key_file=args.key_file, provider=args.provider, saat=args.saat, now=now, zincir=args.zincir,
            timeout=args.timeout,
        )
    except gece.GeceError as e:
        print(f"bellek gece kur: {e}", file=sys.stderr)
        return 2
    for w in res.get("warnings") or ():
        print(f"bellek gece: {w}", file=sys.stderr)
    if res.get("zincir"):
        lines = ["gece LLM denetimi kuruldu · yedek zinciri: " + " → ".join(res["zincir"])
                 + f" (deneme çağrısında çalışan: {', '.join(res.get('zincir_calisan') or [])})"]
    elif res.get("backend") == "cli":
        lines = [f"gece LLM denetimi kuruldu · arka uç: cli ({res['cli']}) · model: {res['model'] or 'CLI varsayılanı'}"]
    else:
        lines = [f"gece LLM denetimi kuruldu · uç nokta: {res['base_host']} · model: {res['model'] or 'varsayılan (llm.py)'}"]
    if res["scheduler"] == "systemd":
        lines.append(f"zamanlayici: systemd (her gün {res['saat']}, Persistent=true)")
    else:
        lines.append("zamanlayici: yok")
        lines.append(res["manual"])
    _out(args, {k: v for k, v in res.items() if k != "manual"}, "\n".join(lines))
    return 0


def cmd_proposals(args) -> int:
    root = find_vault(args.vault)
    now = utcnow()
    if args.op == "list":
        items = [{"id": m["id"], "action": m["action"], "targets": m.get("targets"), "expires_at": m.get("expires_at"),
                  "rationale": m.get("rationale"), "ozet": _proposal_lines(p)}
                 for m, p in night.list_proposals(root, include_expired=args.all)]
        _out(args, items, "\n".join(f"{i['id']} [{i['action']}] {i['targets']} · {i['rationale']}" for i in items) or "(öneri yok)")
        return 0
    found = [(m, p) for m, p in night.list_proposals(root, include_expired=args.op == "revive") if m["id"] == args.id]
    if not found:
        print(f"bellek: öneri yok: {args.id}", file=sys.stderr)
        return 1
    meta, p = found[0]
    if args.op == "show":
        print(p.read_text(encoding="utf-8"))
        return 0
    if args.op == "revive":
        if p.parent.name != ".expired":
            print("bellek: öneri zaten açık", file=sys.stderr)
            return 1
        os.replace(p, root / "proposals" / p.name)
        print(f"açıldı: {args.id} (süresi dolmuşsa kapı yine reddeder; gece yeniden önerir)")
        return 0
    kanal = getattr(args, "kanal", None)
    if kanal:
        # Etkileşimsiz insan kanalı (Telegram düğmesi): yalnız ajan ortamı DIŞINDA kabul edilir; ajan kabuğundan
        # bu çağrıyı kabuk kapısı (shellgate.proposal_decision) ayrıca RET eder. Kimlik, kararı veren Telegram
        # kullanıcısıdır (bot yalnız eşleşmiş sahibin düğmesini iletir).
        kimlik = str(getattr(args, "kimlik", "") or "")
        if _agent_env() or _agent_ancestor():
            print("bellek: öneri kanalı ajan oturumundan kullanılamaz", file=sys.stderr)
            audit.count(root, now, "gate_blocked", reason="proposal_channel_agent")
            return 1
        if not kimlik.isdigit():
            print("bellek: --kanal telegram için sayısal --kimlik gerekir", file=sys.stderr)
            return 2
        ref = f"telegram:{kimlik}:proposal:{args.id}"
    elif _interactive_human():
        ref = f"bellek-cli:proposal:{args.id}"
    elif _opencode_user_shell():
        # OpenChamber Run düğmesi / OpenCode `!komut`: kullanıcının tıkladığı etkileşimsiz insan kanalı.
        kanal, ref = "run", f"opencode-run:proposal:{args.id}"
    else:
        # S-144: ajan ister, kararı kullanıcı verir (pencere ya da Telegram, tek dokunuş). Ajan kendine onay veremez.
        fiil = "ONAYLANSIN" if args.op == "approve" else "REDDEDİLSİN"
        metin = (f"Ajan şu bellek önerisinin {fiil} mı diye soruyor:\n\n{meta['id']} [{meta['action']}] "
                 f"{meta.get('targets')}\n{meta.get('rationale') or ''}\n" + "\n".join(_proposal_lines(p))
                 + "\n\nOnaylıyor musunuz?")
        ozet = p.read_bytes()
        if not _insan_onayi(root, now, "bellek — öneri kararı", metin, {"tur": "oneri", "oneri": meta["id"]},
                            "öneri onayı/reddi yalnız kullanıcı tarafından yapılır: etkileşimli terminal, OpenChamber Run "
                            "düğmesi ya da Telegram", "proposal_non_interactive"):
            return 1
        if not p.is_file() or p.read_bytes() != ozet:
            print("bellek: öneri onay beklenirken değişti; karar uygulanmadı", file=sys.stderr)
            return 1
        now = utcnow()
        kanal, ref = "iste", f"bellek-onay:proposal:{args.id}"
    action = "approve" if args.op == "approve" else "reject"
    already = False
    if action == "approve":
        ok, why = night.gate_check(root, meta, now)
        if not ok and why.startswith("target_inactive:"):
            # Hedeflerin hepsi zaten arşivliyse onayın etkisi önceden uygulanmıştır (ör. kullanıcı elle arşivledi):
            # yeniden arşivlenmez, karar yazılır ve öneri kapanır. Biri bile aktifse ya da başka gerekçe: RET.
            conn = index.connect(root)
            try:
                st = index.validity(conn)
            finally:
                conn.close()
            already = bool(meta.get("targets")) and all(st.get(t) == "archived" for t in meta["targets"])
        if not ok and not already:
            print(f"bellek: kapı reddetti: {why}", file=sys.stderr)
            return 1
    dr = vault.Draft(kind="decision", text=f"öneri {args.id}: {action}" + (f" — {args.reason}" if args.reason else ""),
                     source={"type": "user", "ref": ref, "quote": args.reason or action},
                     authored_by="user", extra={"action": action, "target": args.id, "reason_code": args.reason or action,
                                                "_user_verified": True})
    code = _do_write(root, [dr], args)
    if code == 0 and already:
        print(f"öneri {args.id}: hedef zaten arşivli; onay kaydedildi, öneri kapatıldı")
    if code == 0 and action == "approve" and not already:
        applied = night.apply(root, meta, now, authored_by="user")
        bad = [r for r in applied if r.status not in ("written", "noop")]
        if bad:  # onay kararı yazıldı ama arşivleme reddedildi: öneri açık kalır, sessiz başarı yok
            print("bellek: onay yazıldı ama uygulanamadı: " + "; ".join(r.reason for r in bad), file=sys.stderr)
            return EXIT_REJECTED
    if code == 0:
        (root / "proposals" / ".expired").mkdir(parents=True, exist_ok=True)  # boş klasör git'te yok
        os.replace(p, root / "proposals" / ".expired" / p.name)
        if kanal:
            audit.count(root, now, "proposal_decided", reason=f"{kanal}_{action}")
            _autocommit(root, now, f"bellek: öneri {args.id} {action} ({kanal})")
    return code


def _proposal_lines(p: Path) -> list[str]:
    """Öneri gövdesindeki madde satırları (`- eski: …`, `- yeni: …`): Telegram listesi için kısa özet."""
    from . import frontmatter
    try:
        _, body = frontmatter.parse(p.read_text(encoding="utf-8"))
    except (frontmatter.FrontmatterError, OSError, UnicodeDecodeError):
        return []
    return [ln[2:].strip() for ln in body.splitlines() if ln.startswith("- ")][:6]


def cmd_projects(args) -> int:
    root = find_vault(args.vault)
    if args.op == "add":
        try:
            p = projects.add(root, args.id, args.path or [os.getcwd()], args.title or "", utcnow())
        except ValueError as e:
            print(f"reddedildi: {e}", file=sys.stderr)
            return 3 if str(e).startswith("secret_detected") else 2
        print(f"yazıldı: {p.relative_to(root).as_posix()}")
        return 0
    if args.op == "dir":
        print(projects_dir(root))
        return 0
    if args.op == "which":
        print(projects.resolve_scope(root, args.path[0] if args.path else os.getcwd()))
        return 0
    _out(args, projects.list_projects(root), "\n".join(f"{k}: {', '.join(v) or '-'}" for k, v in projects.list_projects(root).items()) or "(proje yok)")
    return 0


def _uzak_onay_sohbet_sec(adaylar: list[tuple[int, str]]) -> list[int] | None:
    """`kur`da izinli sohbetleri sorar. Bilinen sohbetler (yönlendiricinin eşleştiği, mevcut/eski ayar) numaralı
    listelenir; numara, virgülle birden çok numara ya da elle sohbet kimliği yazılabilir. Liste yalnız öneridir."""
    if adaylar:
        print("Bu hesapta bilinen Telegram sohbetleri:")
        for i, (sid, ad) in enumerate(adaylar, 1):
            print(f"  {i}) {sid}  · {ad}")
        ham = input("Seç (numara; virgülle birden çok; Enter = 1; ya da sohbet kimliğini yaz): ").strip()
    else:
        print("Bilinen Telegram sohbeti bulunamadı (yönlendirici henüz eşleşmemiş olabilir: python3 -m yonlendirici "
              "eslestir).")
        ham = input("İzin verilecek Telegram sohbet kimliği (sayısal; virgülle birden çok): ").strip()
    parcalar = [x.strip() for x in ham.split(",") if x.strip()]
    if not parcalar:
        if adaylar:
            return [adaylar[0][0]]
        print("bellek uzak-onay: en az bir sohbet kimliği gerekir", file=sys.stderr)
        return None
    secim: list[int] = []
    for x in parcalar:
        try:
            n = int(x)
        except ValueError:
            print(f"bellek uzak-onay: '{x}' numara ya da sayısal sohbet kimliği değil", file=sys.stderr)
            return None
        sid = adaylar[n - 1][0] if adaylar and 1 <= n <= len(adaylar) and x.isdigit() and len(x) <= 3 else n
        if sid not in secim:
            secim.append(sid)
    return secim


def _iste_kasasi(arg: str | None) -> Path:
    """`iste`nin kasası. Düzeyler kasaya göre hesaplanır (korumalı yollar, kullanıcının hesabı): çağıran başka kasa
    gösterebilseydi her düzeyi atlardı. Motor bir kasaya gömülüyse kasa odur; değilse ayar dosyasındaki. Başka kasa
    gösteren `--vault` / `BELLEK_VAULT` RET edilir, çalışma dizinine bakılmaz."""
    motor = Path(__file__).resolve().parents[1]
    kasa = motor.parents[1] if motor.name == "motor" and motor.parent.name == ".bellek" else _config_vault()
    if kasa is None or not vault.is_vault(kasa):
        return find_vault(arg)
    kasa = kasa.resolve()
    for v in (arg, os.environ.get("BELLEK_VAULT")):
        if v and Path(v).expanduser().resolve() != kasa:
            raise ValueError(f"bu komut yalnız kendi kasasıyla çalışır ({kasa}); başka kasa gösterilemez")
    return kasa


def cmd_iste(args) -> int:
    """S-144: onay gereken komut (`bellek iste --neden "…" -- <komut>`); eski adı `github-yaz`. Düzeyi `duzey` belirler,
    onayı kullanıcı verir (pencere, terminal, Telegram), motor komutu bir kez çalıştırır."""
    from . import iste
    from .hosts import bridgegate
    komut = list(args.komut or [])
    if komut[:1] == ["--"]:
        komut = komut[1:]
    try:
        root = _iste_kasasi(args.vault)
    except (SystemExit, ValueError) as e:
        print(f"bellek iste: {e}", file=sys.stderr)
        return 2
    try:
        return iste.calistir(komut, os.getcwd(), root, args.neden, utcnow(), bridgegate.check)
    except iste.IsteError as e:
        print(f"bellek iste: {e}", file=sys.stderr)
        return 2


def cmd_pin(args) -> int:
    """S-144 PIN: geri alınamaz işlerin onayı. Kurmak, değiştirmek ve kaldırmak YALNIZ kullanıcının kendi terminalinden."""
    import getpass
    from . import pin, pinkok
    if args.op == "durum":
        d = pin.durum()
        _out(args, d, f"PIN: {'kurulu' if d['kurulu'] else 'kurulu değil (isteğe bağlı: kendi terminalinde ./bellek pin kur)'}"
             + (f" · PIN'le root komutu: {'açık' if d['calistir'] else 'kapalı'}" if d["kurulu"] else "")
             + (f" · KİLİTLİ ({d['bekle_sn']} sn)" if d["bekle_sn"] else ""))
        return 0
    if not _interactive_human():
        print(f"bellek pin {args.op}: yalnız kullanıcının kendi terminalinden çalışır; ajan oturumundan reddedildi. "
              f"Kendi terminalinde: ./bellek pin {args.op}", file=sys.stderr)
        return 1
    try:
        if args.op == "kaldir":
            pin.kaldir()
            print("PIN kaldırıldı; PIN düzeyindeki işler masaüstünde evet/hayır, Telegram'da rastgele kodla onaylanır")
            return 0
        print("PIN: 6-12 rakam. Root komutları, geri alınamaz silme, geçmişi yeniden yazan gönderim ve izin sistemini\n"
              "gevşeten işler bu PIN'i ister (ekranda ve terminalde). Telegram PIN istemez: o kanalda her istek için "
              "rastgele 4 haneli kod gelir; PIN kurmak isteğe bağlıdır.")
        a = getpass.getpass("Yeni PIN: ").strip()
        if pinkok.zayif(a):
            print("bellek pin: 6-12 rakam olmalı; ardışık ya da tekrar eden rakamlar kabul edilmez", file=sys.stderr)
            return 1
        if getpass.getpass("Yeniden: ").strip() != a:
            print("bellek pin: iki giriş aynı değil", file=sys.stderr)
            return 1
        print("Ajanın istediği root komutları PIN'inizle çalıştırılabilsin mi? Evet derseniz PIN'i bilen, bu bilgisayarda "
              "sudo şifresi olmadan root komutu çalıştırabilir.")
        ac = input("[e/H]: ").strip().lower() in ("e", "evet", "y", "yes")
        pin.kur(a, ac)
    except (pin.PinError, EOFError, KeyboardInterrupt) as e:
        print(f"bellek pin: {e or 'vazgeçildi'}", file=sys.stderr)
        return 1
    print(f"PIN kuruldu · PIN'le root komutu: {'açık' if ac else 'kapalı'}")
    return 0


def cmd_otonom(args) -> int:
    """S-150 otonom mod: onay soran işleri sormadan yapmak (uzak sunucu, SSH, Telegram, kendi ajanın). `ac` varsayılanı
    tek dokunuşluk işler; `--pin` PIN düzeyindekileri de kapsar. Kullanıcının kendi terminalinden (SSH dahil) hemen açılır;
    ajan oturumundan açmak bir kez sorulur (PIN düzeyi: onay sistemini gevşetir). Kapatmak onaysızdır."""
    from . import otonom
    root = find_vault(args.vault)
    now = utcnow()
    simdiki = otonom.ayar(root)
    if args.op == "durum":
        son = otonom.son_onaylar(root)
        d = {"otonom": simdiki, "son": son}
        satir = [f"otonom mod: {'AÇIK (' + otonom.ADLAR[simdiki] + ' sormadan yapılır)' if simdiki else 'kapalı'}"]
        satir += [f"  {x.get('ts')} · {x.get('duzey')} · {x.get('komut')}" for x in son]
        _out(args, d, "\n".join(satir))
        return 0
    if args.op == "kapat":
        if simdiki is None:
            print("bellek otonom: zaten kapalı")
            return 0
        res = otonom.kaydet(root, now, None, "kullanıcı kapattı")
        _out(args, res, "otonom mod KAPATILDI: onay gereken işler yine sorulur")
        return 0
    hedef = otonom.PIN if args.pin else otonom.DUGME
    if simdiki == hedef:
        print(f"bellek otonom: zaten açık ({otonom.ADLAR[hedef]})")
        return 0
    if not _interactive_human():
        metin = (f"Ajan otonom modu açmak istiyor: {otonom.ADLAR[hedef]} bundan sonra SORULMADAN yapılacak "
                 f"(policy.json, kasayla birlikte gider). Kapatmak: ./bellek otonom kapat\n\nOnaylıyor musunuz?")
        if not _insan_onayi(root, now, "bellek — otonom mod", metin, {"tur": "otonom", "duzey": "pin"},
                            "otonom modu kendi terminalinde aç: ./bellek otonom ac" + (" --pin" if args.pin else ""),
                            "otonom"):
            return 1
    try:
        res = otonom.kaydet(root, now, hedef, "kullanıcı açtı")
    except otonom.OtonomError as e:
        print(f"bellek otonom: {e}", file=sys.stderr)
        return 1
    _out(args, res, f"otonom mod AÇIK: {otonom.ADLAR[hedef]} artık sorulmadan yapılır (pencere, terminal ve Telegram "
                    "beklenmez). Yasak işler ve PIN'siz root yine yapılmaz. İz: ./bellek otonom durum · Kapatmak: "
                    "./bellek otonom kapat")
    return 0


def cmd_uzak_onay(args) -> int:
    """S-139/S-146 uzak onay: ekrandaki onayları Telegram'dan vermek (tek dokunuş; PIN düzeyinde rastgele 4 haneli kod).
    Açmak/kapatmak YALNIZ kullanıcının kendi etkileşimli terminalinden (ajan kendine onay kanalı kuramaz, kanalı da susturamaz)."""
    import getpass
    from . import uzakonay
    if args.op in ("durum", "bekleyenler"):
        if args.op == "durum":
            d = uzakonay.durum()
            _out(args, d, f"uzak onay: {'AÇIK' if d['etkin'] else 'kapalı'}"
                 + (f" · sohbetler: {', '.join(map(str, d['sohbetler']))} · istek ömrü {d['omur_sn']} sn"
                    if d["etkin"] else "")
                 + f" · bekleyen: {d['bekleyen']}" + (" · KİLİTLİ (çok yanlış deneme)" if d["kilitli"] else "")
                 + ("" if d["destek"] else " · bu sistem desteklemiyor (Unix soketi yok)")
                 + (f"\nUYARI: {d['ayar']} var ama güvenilir/geçerli değil (root'a ait, başkasının yazamadığı dosya "
                    "olmalı): kapalı sayılıyor" if d["guvenilmez"] else "")
                 + ("\nUYARI: kurulu ayar eski (PIN'li) sürümden; artık okunmaz (S-142). Kendi terminalinde yeniden "
                    "kur: ./bellek uzak-onay kur" if d.get("eski_surum") else "")
                 + ("\nUYARI: kullanıcı dizinindeki eski ayar artık okunmaz (S-141); kendi terminalinde yeniden kur: "
                    "./bellek uzak-onay kur" if d["eski_ayar"] else ""))
        else:
            b = uzakonay.bekleyenler()
            _out(args, b, "\n".join(f"{x['id'][:12]} {x['baslik']} (bitiş {x['bitis']})" for x in b) or "bekleyen yok")
        return 0
    if not _interactive_human():
        print(f"bellek uzak-onay {args.op}: yalnız kullanıcının kendi terminalinden çalışır; ajan oturumundan "
              "reddedildi. Kendi terminalinde: ./bellek uzak-onay " + args.op, file=sys.stderr)
        return 1
    if args.op == "kapat":
        try:
            print("uzak onay kapatıldı" if uzakonay.kapat() else "uzak onay zaten kapalı")
        except uzakonay.UzakOnayError as e:
            print(f"bellek uzak-onay: {e}", file=sys.stderr)
            return 1
        return 0
    # kur
    if not uzakonay.destekleniyor():
        print("bellek uzak-onay: bu sistem desteklemiyor (Unix soketi gerekir)", file=sys.stderr)
        return 1
    soh = args.sohbet or []
    if soh:
        try:
            sohbetler = [int(x) for x in soh]
        except ValueError:
            print("bellek uzak-onay: sohbet kimliği sayısal olmalı", file=sys.stderr)
            return 2
    else:
        sohbetler = _uzak_onay_sohbet_sec(uzakonay.bilinen_sohbetler())
        if sohbetler is None:
            return 2
        print(f"İzin verilecek sohbetler: {', '.join(map(str, sohbetler))}")
    token = uzakonay.yonlendirici_token()
    if token:
        print("Telegram bot token'ı yönlendiricinin token dosyasından alındı.")
    else:
        token = getpass.getpass("Telegram bot token'ı (yönlendiricinin token dosyası bulunamadı; 123456789:AA…): ").strip()
    print(f"Ayar root'a ait {uzakonay.AYAR_YOLU} dosyasına yazılır: sudo kendi şifreni sorar.")
    try:
        res = uzakonay.kur(sohbetler, token, omur_sn=args.omur or uzakonay.OMUR_VARSAYILAN)
    except uzakonay.UzakOnayError as e:
        print(f"bellek uzak-onay: {e}", file=sys.stderr)
        return 1
    _out(args, res, f"uzak onay AÇIK · sohbetler: {', '.join(map(str, res['sohbetler']))} · istek ömrü "
         f"{res['omur_sn']} sn\nOnay mesajını bellek kendisi gönderir. Geri alınabilir işler tek düğme; PIN düzeyindeki "
         "işler Onayla'dan sonra Telegram'a gelen rastgele 4 haneli kodu ister (yönlendirici 0.10.0+ gerekir; PIN "
         "kurmanız gerekmez). Kapatmak: ./bellek uzak-onay kapat")
    return 0


def cmd_yetki(args) -> int:
    """Dar sudo yetkisi (S-48). Şifre hiçbir yerde saklanmaz; sınır sudoers'tır, kurulumu kullanıcı yapar."""
    import getpass
    from . import yetki
    try:
        if args.op == "durum":
            rows = yetki.status()
            lines = [f"{'●' if r['etkin'] else '○'} {r['eylem']:<28} sudoers:{'izinli' if r['sudoers'] else '-':<7} "
                     f"{'' if r['sistemde'] else '(bu sistemde yok) '}{r['aciklama']}" for r in rows]
            if not any(r["etkin"] for r in rows):
                lines.append("Etkin eylem yok. Kullanıcı: `bellek yetki kur [eylem …]`, sonra üretilen betiği `sudo sh` ile çalıştırır.")
            lines.append(f"onay: {'her seferinde (masaüstü penceresi)' if yetki.onay_required() else 'YOK'}")
            d = yetki.denetim_kurulu()
            lines.append(f"bağımlılık denetimi: betik {d['betik']} · pacman kancası {d['kanca']}"
                         + ("" if d == {"betik": "güncel", "kanca": "güncel"} else
                            " → `bellek yetki kur` ve üretilen betiği `sudo sh` ile çalıştırın"))
            _out(args, rows, "\n".join(lines))
            return 0
        if args.op == "kur":
            out = Path(args.cikti) if args.cikti else yetki.config_file().with_name("yetki-kur.sh")
            r = yetki.plan_install(args.eylem, getpass.getuser(), out, utcnow(), onay=not args.onaysiz)
            _out(args, r, f"etkin: {', '.join(r['eylemler'])} · onay: {'her seferinde' if r['onay'] else 'YOK'}\nkurulum betiği: {r['betik']}\nsha256: {r['sha256']}\n"
                          f"Önce okuyun, sonra KENDİNİZ çalıştırın: sudo sh {r['betik']}\n"
                          "Doğrulama: bellek yetki durum")
            return 0
        if args.op == "kaldir":
            out = Path(args.cikti) if args.cikti else yetki.config_file().with_name("yetki-kaldir.sh")
            r = yetki.plan_uninstall(out)
            _out(args, r, f"yapılandırmadan çıkarıldı.\nkaldırma betiği: {r['betik']}\nÇalıştırın: sudo sh {r['betik']}")
            return 0
        if args.op == "denetle":
            if not args.eylem:
                print("kullanım: bellek yetki denetle <paket …>", file=sys.stderr)
                return 2
            ok, cikti = yetki.bagimlilik_denetimi(args.eylem)
            print(cikti)
            return 0 if ok else 3
        if args.op == "calistir":
            if not args.eylem:
                print("kullanım: bellek yetki calistir <eylem> [paket …] --neden \"…\"", file=sys.stderr)
                return 2
            try:
                root = find_vault(args.vault)
            except SystemExit:
                root = None
            return yetki.run(args.eylem[0], root, utcnow(), neden=args.neden, extra=args.eylem[1:])
    except yetki.YetkiError as e:
        print(f"bellek yetki: {e}", file=sys.stderr)
        return 2
    return 2


def cmd_skill(args) -> int:
    root = find_vault(args.vault)
    if args.op == "denetle":
        return _skill_denetle(args, root)
    if args.baseline:
        print("bellek: --baseline yalnız `bellek skill denetle --baseline` ile kullanılır", file=sys.stderr)
        return 2
    _out(args, skill.sync(root, utcnow()))
    return 0


def _skill_denetle(args, root: Path) -> int:
    """Kurulu skill'lerin sapma denetimi. Çıplak hâli salt okunurdur (ajan da çalıştırabilir): sapmada çıkış 1.
    `--baseline` bugünkü ağacı KABUL eder: yalnız etkileşimli terminalde insan; ajan kendi kurduğu/değiştirdiği
    skill'i baseline'a yazıp sapmayı gizleyemesin (--adopt/--onayla çıtası + ajan atası denetimi)."""
    from . import skilldenetle
    if args.baseline:
        now = utcnow()
        ata = _agent_ancestor()
        if not _interactive_human() or ata:
            audit.count(root, now, "gate_blocked", reason="skill_baseline_agent")
            print("bellek: skill baseline'ı yalnız etkileşimli terminalden (kullanıcı) yazılır; ajan oturumundan reddedildi"
                  + (f" (ata süreç: {ata})" if ata else ""), file=sys.stderr)
            return 1
        pre = _guard_pre(root)
        res = skilldenetle.baseline_yaz(root, now)
        _engine_commit(root, now, f"bellek: skill baseline ({res['skill_sayisi']} skill, {res['dosya_sayisi']} dosya)",
                       pre, (skilldenetle.BASELINE_REL,))
        _out(args, res, f"skill baseline yazıldı ({res['yol']}, makine {res['makine']}): {res['skill_sayisi']} skill, "
                        f"{res['dosya_sayisi']} dosya · kökler: {', '.join(res['kokler']) or '-'}"
                        + ("\nKISMİ: dosya tavanı aşıldı" if res["kismi"] else ""))
        return 0
    rep = skilldenetle.denetle(root)
    _out(args, rep, skilldenetle.render(rep))
    return 1 if rep["sapma"] else 0


def _setup_target(path: str | None) -> Path:
    """`setup` hedefi: verilen yol; verilmezse içinde bulunulan vault; o da değilse yapılandırmadaki vault; o da
    değilse eski varsayılan `~/bellek` (vault ise: güncellenip otomatik taşınır); hiçbiri değilse `~/bellek-vault`.
    `setup ~/bellek-vault` verildiğinde hedef henüz boş/yoksa ve eski `~/bellek` taşınmamış bir kasa ise ikinci
    boş kasa açılmaz: eski kasa güncellenip `~/bellek-vault`'a otomatik taşınır (S-129, S-130).
    Taşınmış (eski) kasa hedef olmaz: yeni yeri söyleyip durur."""
    from . import kasa

    def _tasinmis(p: Path) -> Path:
        t = kasa.tasindi(p)
        if t:
            raise SystemExit(kasa.tasindi_iletisi(p, t))
        return p

    if path:
        p = _tasinmis(Path(path).expanduser().resolve())
        default_new = (Path.home() / DEFAULT_VAULT_NAME).resolve()
        bos_hedef = not p.is_symlink() and (not p.exists() or (p.is_dir() and not any(p.iterdir())))
        if p == default_new and bos_hedef:
            legacy = (Path.home() / LEGACY_VAULT_NAME).resolve()
            try:
                cv = _config_vault()
            except ValueError:
                cv = None
            cv_ok = cv is None or cv.expanduser().resolve() == legacy
            if vault.is_vault(legacy) and not kasa.tasindi(legacy) and cv_ok:
                return legacy
        return p
    here = Path.cwd().resolve()
    if vault.is_vault(here):
        return _tasinmis(here)
    try:
        cv = _config_vault()
    except ValueError:
        cv = None
    if cv and vault.is_vault(cv) and not kasa.tasindi(cv):
        return cv.resolve()
    legacy = (Path.home() / LEGACY_VAULT_NAME).resolve()
    if vault.is_vault(legacy) and not kasa.tasindi(legacy):
        return legacy
    root = (Path.home() / DEFAULT_VAULT_NAME).resolve()
    if root.exists() and not vault.is_vault(root) and (not root.is_dir() or any(root.iterdir())):
        raise SystemExit(f"bellek: varsayılan vault yeri {root} dolu ve vault değil; hedefi açıkça ver: "
                         "`bellek setup <klasör>`")
    return root


def _setup_projects(root: Path, explicit: str | None) -> Path:
    """Proje çalışma klasörünü oluşturur ve yapılandırmaya yazar. Yapılandırma başka bir vault'u
    gösteriyorsa ona dokunulmaz (kullanıcının seçimi korunur)."""
    proj = Path(explicit).expanduser().resolve() if explicit else projects_dir(root)
    proj.mkdir(parents=True, exist_ok=True)
    cfg = _read_config()
    mine = not cfg.get("vault") or Path(cfg["vault"]).expanduser().resolve() == root
    if mine and (cfg.get("vault") != str(root) or cfg.get("projects") != str(proj)):
        cfg.update({"vault": str(root), "projects": str(proj)})
        f = _config_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="")
    return proj


def _setup_dil(root: Path, kod: str, ad: str) -> None:
    """Seçilen dili kullanıcı yapılandırmasına yazar (`dil`, `dil_adi`); başka vault'un yapılandırmasına dokunmaz."""
    cfg = _read_config()
    if cfg.get("vault") and Path(cfg["vault"]).expanduser().resolve() != root:
        return
    if cfg.get("dil") == kod and cfg.get("dil_adi") == ad and cfg.get("vault"):
        return
    cfg.update({"vault": str(root), "dil": kod, "dil_adi": ad})
    f = _config_file()
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="")


def _dil_coz(deger: str) -> tuple[str, str]:
    """`--dil` değeri: tr/en (ya da Türkçe/English) yerleşik dile, başka her şey kullanıcının yazdığı ada çözülür."""
    from . import sihirbaz
    v = " ".join(deger.split())[:sihirbaz.DIL_ADI_EN_FAZLA]
    for kod, isim in sihirbaz.DILLER:
        if v.lower() in (kod, isim.lower(), {"tr": "turkce", "en": "ingilizce"}[kod]):
            return kod, isim
    return v, v


def _setup_sihirbaz(args, root: Path) -> Path | None:
    """Etkileşimli ilk kurulum (dil → işletim sistemi → varsayılanlar). Seçimleri `args`'a işler; vazgeçilirse None."""
    from . import sihirbaz
    proj = None if args.no_projects else (
        Path(args.projects).expanduser().resolve() if args.projects else projects_dir(root))
    try:
        s = sihirbaz.calistir(root, proj)
    except sihirbaz.Iptal as e:
        print(sihirbaz.iptal_metni(e))
        return None
    root = _setup_target(str(s["vault"]))
    if s["projeler"] is not None and s["projeler"] != proj:
        args.projects = str(s["projeler"])
    args.no_vektor = not s["vektor"]
    args.no_gece = not s["gece"]
    args.no_openchamber = not s["openchamber"]
    args.global_bridge = s["global"]
    args.no_global = not s["global"]
    args.no_git = not s["git"]
    args.vcredist = bool(s.get("vcredist"))
    args.dil = s["dil"]
    args.dil_adi = s["dil_adi"]
    return root


def cmd_setup(args) -> int:
    from .hosts import install
    from . import sihirbaz
    root = _setup_target(args.path)
    if sihirbaz.gerekli(args, _interactive_human()):
        root = _setup_sihirbaz(args, root)
        if root is None:
            return 1
    elif getattr(args, "dil", None):
        args.dil, args.dil_adi = _dil_coz(args.dil)
    was_existing_vault = vault.is_vault(root)
    from . import cihaz as _cihaz
    _tanitildi = bool(_cihaz.kimlik().get("tanitildi"))  # kasadaki cihaz parçaları kurulmadan önce
    hosts = tuple(args.host) if args.host else install.HOSTS
    from . import vcs
    pre = _guard_pre(root)
    done = install.setup(root, hosts, python=args.python, dil=getattr(args, "dil", None),
                         dil_adi=getattr(args, "dil_adi", None))
    if getattr(args, "dil", None):
        _setup_dil(root, args.dil, args.dil_adi)
    index.catch_up(root, utcnow())
    git_line = "  git: kapalı (git kurulu değil)"
    if vcs.available() and not args.no_git:
        g = vcs.init(root, utcnow(), trusted=vcs.trust_except(vcs.ENGINE_WRITES, pre))
        git_line = f"  git: takip açık ({'yeni depo' if g['created'] else 'mevcut depo'}); yazımlar yerel commit olur, push yok"
    elif args.no_git:
        git_line = "  git: --no-git ile kapalı (`bellek git init` ile açılır)"
    # Git dosya kipini taşımaz: klonlanmış kasada günlük ve benzeri hassas dosyalar umask'la (0644) gelir.
    from . import bakim
    sikilasan = bakim.tighten(root)
    print(f"taşınabilir vault hazır: {root}")
    _ev = os.environ.get("BELLEK_VAULT", "").strip()
    if _ev and Path(_ev).expanduser().resolve() != Path(root).resolve():
        # `setup` hedefini BELLEK_VAULT'tan almaz; öteki komutlar ise önce ona bakar: kurulan kasa "bulunamaz".
        print(f"  dikkat: BELLEK_VAULT başka bir yeri gösteriyor ({_ev}); öteki komutlar o yolu kullanır. Bu kasa "
              "için BELLEK_VAULT'u kaldırın ya da bu yola ayarlayın", file=sys.stderr)
    print(git_line)
    if sikilasan:
        print(f"  izinler: {len(sikilasan)} hassas dosya/dizin yalnız sahibine açıldı (git dosya kipini taşımaz)")
    if not args.no_projects:
        print(f"  projeler: {_setup_projects(root, args.projects)} (varsayılan proje çalışma klasörü)")
    if not getattr(args, "no_cihaz_parcalari", False):
        _cihaz_parcalari_geri(root, _tanitildi, getattr(args, "cihazdan", None))
    from .hosts import skills_builtin
    print(f"  motor: {install.EMBED_DIR}/ · hostlar: {', '.join(hosts)} · skill: {', '.join(skills_builtin.SKILLS)}")
    print("  Bu klasörde `claude`, `opencode`, `pi` ya da `omp` açmak yeterli. Codex için /hooks ile güven onayı ver.")
    _kt = _katalog_oto_tazele(root)
    if _kt:
        print(f"  {_kt}")
    from . import senkron as _senkron
    if _senkron.otomatik_etkin(root) and _senkron.list_remotes(root):
        _sy = senkron_durum(root, utcnow())
        _son = (_sy.get("son") or {}).get("ts")
        print(f"  otomatik senkron: AÇIK (uzak {_sy.get('uzak')}) — oturum başında/sonunda kendiliğinden eşitlenir"
              + (f"; son: {_son}" if _son else "; ilk senkron oturum başında"))
    if "hermes" in hosts:
        print(f"  Hermes: eklenti {root}/.hermes/plugins/bellek — etkinleştirmek için ~/.hermes/plugins/ altına bağlayın.")
    if not getattr(args, "no_vektor", False) and os.environ.get("BELLEK_VEKTOR") != "0":
        from . import vektor
        cur_v = vektor.installed_config()
        if not vektor.supported():  # Windows: kapsam dışı, hata değil (sayaç/commit yok)
            print("  vektör: bu platformda desteklenmiyor; arama sözcüksel")
        elif cur_v is not None:
            print(f"  vektör: zaten kurulu ({cur_v['python']}, cihaz {vektor.device_of(cur_v).upper()})")
        else:
            vnow = utcnow()
            from . import vcredist
            if getattr(args, "vcredist", False) and vcredist.eksik():
                print("  Visual C++ çalışma kitaplığı kuruluyor (resmi Microsoft paketi; yönetici onayı istenebilir)…")
                vc = vcredist.kur()
                print("  Visual C++: " + (f"kuruldu ({vc['yol']})" if vc["ok"] else f"kurulamadı ({vc['neden']})"))
            vres = vektor.install(root, device="cpu", python=args.python, now=vnow, quiet=True)
            if vres["ok"]:
                print(f"  vektör: kuruldu ({vres['python']}, cihaz {vres['device'].upper()}); sunucu oturum başında açılır")
            else:
                audit.count(root, vnow, "failopen_total", where="setup:vektor",
                            stage=vres.get("stage", "?"), reason=vres["reason"][:120])
                if vcs.is_repo(root) and not args.no_git:
                    _autocommit(root, vnow, "bellek: setup (vektör atlandı)")
                print(f"  vektör: kurulamadı ({vres['reason']}); arama sözcüksel kalır — tekrar: ./bellek vektor kur")
    # S-122: global köprü varsayılan açık (sihirbazla aynı); `--no-global` ya da BELLEK_GLOBAL=0 atlar, `--global` zorlar.
    if getattr(args, "global_bridge", False) or (not getattr(args, "no_global", False)
                                                 and os.environ.get("BELLEK_GLOBAL") != "0"):
        gnow = utcnow()
        gres = install.install_global_detected(root, hosts, python=args.python)
        if gres["bridged"]:
            undo = " · ".join(f"bellek install --host {h} --global --uninstall" for h in gres["bridged"])
            print(f"  global köprü: {', '.join(gres['bridged'])} (geri al: {undo})")
            if "codex" in gres["bridged"]:
                print("  not: Codex küresel kancası için Codex içinde /hooks ile güven onayı gerekir")
        elif not gres["failed"]:
            print("  global köprü: kurulu host CLI bulunamadı (sonradan: bellek install --host <host> --global --vault <vault>)")
        for h, why in gres["failed"]:
            audit.count(root, gnow, "failopen_total", where="setup:global", host=h, error=why[:120])
            print(f"  global köprü UYARI ({h}): {why}")
        if gres["failed"] and vcs.is_repo(root) and not args.no_git:
            _autocommit(root, gnow, "bellek: setup (global köprü uyarısı)")
    if not getattr(args, "no_gece", False):
        from . import gece
        cur_g = gece.load_config()
        if cur_g is not None:
            be = f"cli ({cur_g['cli']})" if cur_g.get("cli") else f"uç nokta ({cur_g.get('base_host') or '?'})"
            print(f"  gece LLM: zaten kurulu ({be}, {cur_g.get('saat') or gece.DEFAULT_SAAT})")
        else:
            gnow = utcnow()
            import shutil as _sh
            from . import llm as _llm
            if any(_sh.which(c) for c in _llm.CLI_BACKENDS):
                try:
                    # cli=None: `gece kur` ile aynı otomatik seçim (deneme çağrısı, reddedilen modelde claude'a geçiş).
                    gres = gece.install(root, now=gnow)
                except (gece.GeceError, OSError) as e:
                    audit.count(root, gnow, "failopen_total", where="setup:gece", error=str(e)[:120])
                    if vcs.is_repo(root) and not args.no_git:
                        _autocommit(root, gnow, "bellek: setup (gece atlandı)")
                    print(f"  gece LLM: kurulamadı ({e}) — sonradan: ./bellek gece kur")
                else:
                    for w in gres.get("warnings") or ():
                        print(f"  gece LLM uyarı: {w}")
                    sch = f"systemd {gres['saat']}" if gres["scheduler"] == "systemd" else "zamanlayıcı yok (elle)"
                    be = ("yedek zinciri: " + " → ".join(gres["zincir"])) if gres.get("zincir") else f"cli: {gres['cli']}"
                    print(f"  gece LLM: kuruldu ({be}, {sch}) — kapatmak: ./bellek gece kaldir")
            else:
                print("  gece LLM: giriş yapılmış OpenCode veya Claude Code bulunamadı — sonradan: ./bellek gece kur (veya --base URL)")
    if not getattr(args, "no_openchamber", False):
        from . import openchamber
        onow = utcnow()
        try:
            ores = openchamber.oto_kur(now=onow)
        except OSError as e:
            ores = {"ok": False, "neden": f"yazma hatası ({type(e).__name__}); dosyaya dokunulmadı", "yazilan": {},
                    "bekleyen": [], "kullanici": [], "yedekler": []}
        if not ores["ok"]:
            audit.count(root, onow, "failopen_total", where="setup:openchamber", reason=(ores.get("neden") or "")[:120])
            if vcs.is_repo(root) and not args.no_git:
                _autocommit(root, onow, "bellek: setup (openchamber atlandı)")
        if not ores.get("yok"):  # OpenChamber/OpenCode yoksa sessiz: sonradan kurulursa oturum başı kancası yakalar
            print("  " + openchamber.oto_metin(ores) + (f" (yedek: {', '.join(ores['yedekler'])})" if ores.get("yedekler") else ""))
    # S-158: yeni kasada otonom mod varsayılan açık (tek dokunuşluk işler); var olan kasanın seçimi değişmez.
    oto = getattr(args, "otonom", None) or (None if was_existing_vault else "dugme")
    if oto and oto != "kapali":
        _setup_otonom(root, oto, was_existing_vault)
    if was_existing_vault:
        from . import kasa
        mig = kasa.otomatik_tasi(root, utcnow())
        for ln in kasa.otomatik_ozet(mig):
            print("  " + ln)
        sil = _kasa_eski_temizle(root)  # S-131: taşıma doğrulanınca eski klasör silinir (bekleyen eski de)
        if sil:
            for ln in kasa.silme_ozet(sil):
                print("  " + ln)
    if args.json:
        print(json.dumps(done, ensure_ascii=False, indent=2))
    return 0


def _setup_otonom(root: Path, deger: str, was_existing_vault: bool) -> None:
    """S-150 `setup --otonom`: yeni kasada (ilk kurulum, kullanıcı isteğiyle) ya da kullanıcının kendi terminalinde modu
    açar. Var olan kasada ajan oturumundan açılmaz: korumalı ayarı kurulum yeniden çalıştırılarak gevşetmek olurdu."""
    from . import otonom
    if was_existing_vault and not _interactive_human():
        print("  otonom mod: var olan kasada kurulumdan açılmaz; ./bellek otonom ac" + (" --pin" if deger == "pin" else ""))
        return
    try:
        otonom.kaydet(root, utcnow(), deger, "kurulumda açıldı")
    except (OSError, ValueError, otonom.OtonomError) as e:
        print(f"  otonom mod: açılamadı ({e}) — sonradan: ./bellek otonom ac")
        return
    print(f"  otonom mod: AÇIK ({otonom.ADLAR[deger]} sorulmadan yapılır) — kapatmak: ./bellek otonom kapat")


def _record_version(root: Path, res: dict) -> str:
    """Güncellemeden sonra sürüm kaydını yazar (anahtar: entity=bellek, attribute=sürüm).

    Kaynağı VERSION dosyası olduğu için her güncelleme önceki sürüm kaydını bayatlatır; yeni kaydı
    burada yazmak hem bayat kaynak uyarısını hem de ajanların eski sürümü söylemesini önler.
    Anahtarlı yazım önceki sürüm kaydını kendiliğinden geçersiz kılar. Yazım başarısızsa güncelleme
    bozulmaz; sonuç kodu raporlanır."""
    from .hosts import install
    ver = res["available"]
    dr = vault.Draft(kind="fact", scope="global", entity="bellek", attribute="sürüm", authored_by="agent",
                     text=f"bellek'in güncel sürümü {ver} (çalışan motor .bellek/motor; geliştirme kaynağı "
                          f"{res['source']}); önceki sürüm {res['current']}.",
                     source={"type": "file", "ref": f"{install.EMBED_DIR}/VERSION", "quote": ver},
                     extra={"tags": ["bellek", "guncel", "surum", "versiyon"]})
    now = utcnow()
    try:
        out = vault.write_retry(root, [dr], now=now, turn_id=f"update-{now}", session="")
    except LockBusy:
        return "rejected: lock_busy"
    r = out[0]
    return f"{r.status}: {r.id or '-'}" + (f" ({r.reason})" if r.reason else "")


def _update_openchamber(root: Path) -> str:
    """S-123: güncellemeden sonra önerilen OpenChamber ayarlarını YENİ motorla kurar (eski süreç eski modülü
    tutuyor olabilir). Arıza güncellemeyi bozmaz; ayrıca sonraki oturum başı kancası yeniden dener."""
    if os.environ.get("BELLEK_OPENCHAMBER", "").strip() == "0":
        return ""
    import subprocess
    from .senkron import _launcher
    motor = root / ".bellek" / "motor" / "bin" / "bellek"  # güncellemenin yeni yazdığı gömülü motor
    launcher = [sys.executable, str(motor)] if motor.is_file() else _launcher()
    try:
        r = subprocess.run([*launcher, "openchamber", "--oto", "--json", "--vault", str(root)], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL, cwd=str(root))
        from . import openchamber
        return openchamber.oto_metin(json.loads(r.stdout))
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return f"OpenChamber: atlandı ({type(e).__name__}); sonraki oturum başında yeniden denenir"


def _update_ortak(root: Path) -> str:
    """Güncellemeden sonra ortak MCP/skill eşitlemesini YENİ motorla çalıştırır: köprü ve başlık yardımcısı
    komutları yeni motorun yolunu gösterir."""
    if os.environ.get("BELLEK_ORTAK", "").strip() == "0":
        return ""
    import subprocess
    from .senkron import _launcher
    motor = root / ".bellek" / "motor" / "bin" / "bellek"
    launcher = [sys.executable, str(motor)] if motor.is_file() else _launcher()
    try:
        r = subprocess.run([*launcher, "ortak", "--uygula", "--json", "--vault", str(root)], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=180, stdin=subprocess.DEVNULL, cwd=str(root))
        d = json.loads(r.stdout)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return f"ortak MCP/skill: atlandı ({type(e).__name__}); sonraki gece turunda yeniden denenir"
    if not d.get("eklenen") and not d.get("hatalar"):
        return ""
    return f"ortak MCP/skill: {len(d.get('eklenen') or [])} eklendi" + (f", HATA: {d['hatalar'][0]}" if d.get("hatalar") else "")


def _kasa_eski_temizle(root: Path, *, yalniz_yeni: bool = False) -> dict | None:
    """S-131: bu kasanın (eski ya da yeni yeri) tamamlanmış taşımasından kalan eski klasörü, doğrulama geçerse
    yeni kasanın motoruyla siler. Bekleyen bir şey yoksa None; arıza hiçbir akışı bozmaz."""
    from . import kasa
    try:
        if not kasa.temizlik_gerekli():
            return None
        g = kasa._gunluk_oku() or {}
        r = Path(root).expanduser().resolve()
        yeni = Path(g["yeni"]).expanduser().resolve()
        if r != yeni and (yalniz_yeni or r != Path(g["eski"]).expanduser().resolve()):
            return None
        return kasa.eski_sil_calistir(Path(g["yeni"]), utcnow())
    except (OSError, KeyError, TypeError, ValueError) as e:
        return {"durum": "ertelendi", "neden": f"{type(e).__name__}: {e}"}


def _update_kasa_tasi(root: Path) -> dict:
    """S-130: güncellemeden sonra eski `~/bellek` kasasını YENİ motorla `~/bellek-vault`'a otomatik taşır.
    Aday değilse alt süreç açmaz (`gerek_yok`); arıza motor güncellemesini bozmaz."""
    from . import kasa
    aday, neden = kasa.otomatik_aday(root)
    if not aday:
        return {"durum": "gerek_yok", "kaynak": str(root), "neden": neden}
    import subprocess
    from .senkron import _launcher
    motor = root / ".bellek" / "motor" / "bin" / "bellek"
    launcher = [sys.executable, str(motor)] if motor.is_file() else _launcher()
    try:
        r = subprocess.run([*launcher, "kasa", "tasi", "--oto", "--json", "--vault", str(root)],
                           capture_output=True, text=True, encoding="utf-8", errors="replace",
                           timeout=600, stdin=subprocess.DEVNULL, cwd=str(root))
        d = json.loads(r.stdout)
        return d if isinstance(d, dict) else {"durum": "ertelendi", "neden": "geçersiz yanıt"}
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        return {"durum": "ertelendi", "neden": f"çalıştırılamadı ({type(e).__name__}); elle: bellek kasa tasi"}


def _katalog_oto_tazele(root: Path) -> str:
    """Kurulum ve sürüm güncellemesinde ek paket kataloğunu kendiliğinden çeker (0.95.0). Ağ yoksa önbellekten
    sürer ve bunu söyler; hiçbir zaman komutu düşürmez. `BELLEK_GUNCELLEME=0` / `BELLEK_EXTRA=0` kapatır."""
    from . import guncelleme
    if os.environ.get("BELLEK_EXTRA", "").strip() == "0" or not guncelleme.ayar()["kontrol"]:
        return ""
    try:
        d = extra.hazirla(root, utcnow(), max_yas_saat=0)
    except Exception:  # noqa: BLE001
        return ""
    if d.get("tazelendi"):
        return "ek paket kataloğu güncellendi"
    return "ek paket kataloğu: " + (extra.onbellek_notu(d) or "ağ yok, katalog çekilemedi")


def cmd_update(args) -> int:
    from .hosts import install
    from . import vcs
    root = find_vault(args.vault)
    if not args.check:
        # Çok cihazlı kasa (P3): motoru yalnız yönetici günceller; uydu yeni motoru senkronla alır (.bellek/motor
        # kasada izlenir). `--check` salt okunurdur, her cihazda çalışır. Yönetici seçilmemişse bugünkü gibi.
        from . import tekil
        tk = tekil.karar(root, "update", utcnow())
        if not tk["izin"]:
            res = {"status": "uydu", "rol": tk["rol"], "neden": tk["neden"]}
            _out(args, res, f"bellek update: atlandı — {tk['neden']}; yeni motor senkronla gelir")
            return 1
    pre = [] if args.check else _guard_pre(root)
    res = install.update(root, Path(args.source).expanduser() if args.source else None, check_only=args.check)
    if res["status"] == "updated":
        if res["current"] != res["available"]:
            res["version_record"] = _record_version(root, res)
        # Motor, kanca dosyaları ve (yeni motorun `install --refresh`'i tamamladıysa) politika bu komutun
        # kendi yazımıdır; komuttan önce zaten şüpheli olan yol güvenilmez, tur sonu uyarısında kalır.
        # Kaynak (`SOURCE`, bu vault'ta `.bellek/kaynak`) kapıda korunmaz: geliştirme dizinidir. Ajan oturumundan
        # çalışan güncelleme engellenmez (geliştirme akışı budur) ama commit iletisinde görünür: `git log`
        # motoru kimin değiştirdiğini ayırt eder.
        who = "" if _interactive_human() else " (ajan oturumundan)"
        _engine_commit(root, utcnow(), f"bellek: motor {res['current']} → {res['available']}{who}", pre,
                       vcs.ENGINE_WRITES)  # 0.55.1'den beri vault kökü başlatıcısı da tazelenir
        res["policy"] = _policy_report(root)
        kasa_res = _update_kasa_tasi(root)
        active_root = root
        if kasa_res.get("durum") != "gerek_yok":
            res["kasa"] = kasa_res
            if kasa_res.get("durum") == "tasindi":
                active_root = Path(kasa_res["yeni"])
        res["openchamber"] = _update_openchamber(active_root)
        res["ortak"] = _update_ortak(active_root)
        res["katalog"] = _katalog_oto_tazele(active_root)
    hosts_line = ""
    if res.get("refreshed") is not None:
        n = len(res["refreshed"])
        hosts_line = f"\n  host dosyaları: {n} dosya değişti" if n else "\n  host dosyaları: değişiklik yok (dokunulmadı)"
    if res.get("version_record"):
        hosts_line += f"\n  sürüm kaydı: {res['version_record']}"
    if res.get("policy"):
        hosts_line += f"\n  politika: {res['policy']}"
    if isinstance(res.get("kasa"), dict):
        from . import kasa
        for ln in kasa.otomatik_ozet(res["kasa"]):
            hosts_line += f"\n  {ln}"
    if res.get("openchamber"):
        hosts_line += f"\n  {res['openchamber']}"
    if res.get("ortak"):
        hosts_line += f"\n  {res['ortak']}"
    if res.get("katalog"):
        hosts_line += f"\n  {res['katalog']}"
    if not args.check:
        # S-131: en sonda, yeni kasanın motoruyla: bu süreç eski klasördeki motordan çalışıyor olabilir.
        from . import kasa
        sil = _kasa_eski_temizle(root)
        if sil:
            res["kasa_eski"] = sil
            for ln in kasa.silme_ozet(sil):
                hosts_line += f"\n  {ln}"
    _out(args, res, f"{res['status']}: {res['current']} → {res['available']} ({res['source']})" + hosts_line + (f"\n{res['error']}" if res.get("error") else ""))
    return 0 if res["status"] in ("updated", "up_to_date", "available") else 1


def cmd_rollback(args) -> int:
    from . import vcs
    from .hosts import install
    root = find_vault(args.vault)
    pre = _guard_pre(root)
    res = install.rollback(root)
    # Önceki motor (`.bellek/motor.prev`) git'te izlenmez; ajan onu Bash ile değiştirip geri alma
    # yaptırabilir. Bu yüzden geri alınan motor yalnız etkileşimli terminalde kendiliğinden işlenir;
    # ajan oturumunda tur sonu uyarısı + `bellek commit --onayla .bellek/motor` (kullanıcı) gerekir.
    if vcs.is_repo(root):
        if _interactive_human():
            res["commit"] = _engine_commit(root, utcnow(), f"bellek: motor geri alındı → {res['version']}", pre,
                                           (vcs.MOTOR_DIR,))
        else:
            res["note"] = "geri alınan motor commit edilmedi; kullanıcı terminalden `bellek commit --onayla .bellek/motor`"
    _out(args, res)
    return 0


def cmd_sistem(args) -> int:
    """S-111: donanım, GPU, vektör durumu ve S-83 kıyası (salt okunur; `--yeniden` önbelleği tazeler)."""
    from . import sistem
    now = utcnow()
    try:
        root = find_vault(args.vault)
    except SystemExit:
        if args.yeniden or args.tara:
            raise
        root = None
    if args.tara:
        sistem.refresh_cache(root, now=now, rearm=False)
        return 0
    if args.yeniden:
        info = sistem.refresh_cache(root, now=now, rearm=True)
    else:
        info = sistem.probe(root, now=now)
    _out(args, info, sistem.render(info))
    return 0


def _vcredist_hazirla(izin: bool, sor=input) -> bool:
    """Windows'ta vektör için VC++ çalışma kitaplığı. Eksik değilse True. Eksikse: `--vcredist` verildiyse ya da
    etkileşimli kullanıcı onaylarsa resmi Microsoft paketini kurar (yönetici onayı penceresi açılır). Ajan/terminalsiz
    yolda sormaz; False döner ve neden yazılır (kurulum ~450 MB indirmeden önce durur)."""
    from . import vcredist
    if not vcredist.eksik():
        return True
    if not izin and _interactive_human():
        try:
            c = sor("bellek vektor: Microsoft Visual C++ çalışma kitaplığı eksik (vektör araması için gerekli). "
                    "Resmi Microsoft paketi kurulsun mu? Yönetici onayı istenir. [E/h]: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            c = "h"
        izin = c in ("", "e", "evet", "y", "yes")
    if not izin:
        print(f"bellek vektor: {vcredist.NEDEN}", file=sys.stderr)
        return False
    print("bellek vektor: Microsoft Visual C++ çalışma kitaplığı kuruluyor (resmi paket, imza denetimli)…", file=sys.stderr)
    r = vcredist.kur()
    if not r["ok"]:
        print(f"bellek vektor: Visual C++ kitaplığı kurulamadı ({r['neden']}); arama sözcüksel kalır", file=sys.stderr)
        return False
    print(f"bellek vektor: Visual C++ kitaplığı hazır ({r['yol']})", file=sys.stderr)
    return True


def cmd_vektor(args) -> int:
    import shutil
    import subprocess
    from . import constants as C
    from . import vektor
    root = find_vault(args.vault)
    if args.op == "serve":
        import importlib.util
        # Sunucuyu motor, `vektor kur`un sanal ortam Python'uyla başlatır; sistem Python'unda gömme paketleri yoktur.
        # Elle çalıştırılınca iç hata kaydı değil, yol gösteren ileti.
        eksik = [m for m in ("numpy", "fastembed") if importlib.util.find_spec(m) is None]
        if eksik:
            print(f"bellek vektor serve: {', '.join(eksik)} bu Python'da yok. Sunucuyu arama kendiliğinden açar; "
                  "kurulu değilse önce `bellek vektor kur`, durum için `bellek vektor durum`", file=sys.stderr)
            return 1
        from . import vektor_sunucu
        index.catch_up(root, utcnow(), refresh_sources=False)
        return vektor_sunucu.serve(root, idle_s=vektor.idle_for(root), device=vektor.device_of(vektor.load_config()))
    if args.op == "kapat":
        r = vektor.request(root, {"op": "quit"}, 2.0)
        _out(args, {"stopped": r is not None}, "sunucu kapatıldı" if r else "çalışan sunucu yok")
        return 0
    if args.op == "durum":
        cfg = vektor.load_config()
        st = vektor.request(root, {"op": "stat"}, 2.0) if cfg else None
        d = {"enabled": cfg is not None, "config": str(vektor.config_path()), "env_off": os.environ.get("BELLEK_VEKTOR") == "0",
             "server": st, "socket": str(vektor.endpoint_path(root) if vektor.tcp_mode() else vektor.socket_path(root)),
             "transport": "tcp-loopback" if vektor.tcp_mode() else "unix", "model": vektor.MODEL_ID}
        d["temp_vault"] = vektor.is_temp_vault(root)
        d["supported"] = vektor.supported()
        if not d["supported"]:
            txt = "vektör: bu platformda desteklenmiyor; arama sözcüksel"
        elif cfg is None:
            txt = "vektör araması kapalı (kurmak için: bellek vektor kur)"
        elif st is None and not vektor.enabled(root):
            txt = "vektör araması bu vault için kapalı: geçici dizinde (deneme/test kasası); açmak için BELLEK_VEKTOR=1"
        elif st is None:
            txt = "vektör araması açık; sunucu çalışmıyor (ilk aramada ya da oturum başında kendiliğinden açılır)"
        else:
            m = st.get("mem_mb", {})
            want, got = vektor.device_of(cfg), st.get("device", "cpu")
            dev = got.upper() if got == want else f"{got.upper()} (ayarda {want.upper()}; GPU açılamadı, günlük: {vektor.log_path(root)})"
            txt = (f"vektör araması açık; sunucu pid {st.get('pid')}, cihaz {dev}, {st.get('count')} kayıt, "
                   f"RAM {m.get('VmRSS')} MB (tepe {m.get('VmHWM')} MB), boşta {st.get('idle_s') / 60:.0f} dk sonra kapanır")
        _out(args, d, txt)
        return 0
    if args.op == "kaldir":
        vektor.request(root, {"op": "quit"}, 2.0)
        removed = []
        for pth in (vektor.config_path(), root / ".index" / "vektor.db"):
            if pth.exists():
                pth.unlink()
                removed.append(str(pth))
        for d in (vektor.data_dir(), vektor.model_cache_dir()):
            if d.exists():
                _io.rmtree(d)
                removed.append(str(d))
        _out(args, {"removed": removed}, "kaldırıldı:\n" + "\n".join(removed) if removed else "kurulu değil")
        return 0
    # kur: sanal ortam + fastembed + model indirme + ayar. Sistem Python'una paket kurulmaz.
    print(f"bellek vektor: model {vektor.MODEL_REPO} ({vektor.MODEL_FILE}, ~219 MB) Gemma lisansıyla gelir: "
          "https://ai.google.dev/gemma/terms", file=sys.stderr)
    device = "cuda" if args.gpu else "cpu"
    if args.gpu:
        print("bellek vektor: GPU (NVIDIA, CUDA 13): onnxruntime-gpu ve CUDA/cuDNN kitaplıkları sanal ortama iner "
              "(~2,4 GB); sunucu ~0,5 GB daha fazla RAM tutar.", file=sys.stderr)
    if not _vcredist_hazirla(getattr(args, "vcredist", False)):
        return 1
    res = vektor.install(root, device=device, python=args.python, now=utcnow(), quiet=False)
    if not res["ok"]:
        print(f"bellek vektor: kurulum adımı başarısız ({res['reason']}); ayar yazılmadı, arama sözcüksel kalır",
              file=sys.stderr)
        return 1
    got = res["device"]
    if args.gpu and got != "cuda":
        print("bellek vektor: GPU paketleri kuruldu ama CUDA sağlayıcısı açılmadı (sürücü/kart?); CPU ile devam. "
              "CPU'ya temiz dönmek için: bellek vektor kur", file=sys.stderr)
    _out(args, res["config"], f"vektör araması kuruldu ({res['python']}, cihaz {got.upper()}); sunucu arka planda açılıyor")
    return 0


def cmd_ses(args) -> int:
    """İsteğe bağlı Türkçe seslendirme: EMA Lightning yerel sunucusu (S-84). Sanal ortam + systemd --user servisi."""
    import shutil
    import subprocess
    from . import ses
    from .edge import ses_api
    cfg = ses.load_config()
    port = args.port or (cfg or {}).get("port") or ses.PORT
    systemctl = shutil.which("systemctl")

    def ctl(*a) -> int:
        return subprocess.run([systemctl, "--user", *a], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode

    if args.op == "durum":
        st = ses_api.info(port) if cfg else None
        up = st is not None
        loaded = bool((st or {}).get("loaded"))
        d = {"enabled": cfg is not None, "running": up, "model_loaded": loaded, "port": port,
             "config": str(ses.config_path()), "openchamber": ses.openchamber_fields(port)}
        if cfg is None:
            txt = "seslendirme kurulu değil (kurmak için: bellek ses kur)"
        else:
            txt = f"seslendirme kurulu; sunucu {'çalışıyor' if up else 'çalışmıyor'} (http://127.0.0.1:{port}/v1)"
            if up:
                if loaded:
                    left = (st or {}).get("idle_minutes_left")
                    txt += f"\nmodel RAM'de" + (f" (boşta kalma süresinden {left} dk kaldı)" if isinstance(left, int) else "")
                else:
                    txt += "\nmodel RAM'de değil; ilk ses isteğinde yüklenir"
            txt += "\nOpenChamber → Ayarlar → Ses: " + "; ".join(f"{k}: {v}" for k, v in d["openchamber"].items())
        _out(args, d, txt)
        return 0
    if args.op == "kaldir":
        removed = []
        # Servise yalnız bellek'in kendi birim dosyası varsa dokunulur: aynı adlı, elle kurulmuş bir servis ya da
        # yalıtılmış (XDG) bir deneme gerçek servisi durdurmamalı.
        managed = bool(systemctl) and ses.unit_path().exists()
        if managed:
            ctl("disable", "--now", ses.SERVICE)
        for pth in (ses.unit_path(), ses.config_path()):
            if pth.exists():
                pth.unlink()
                removed.append(str(pth))
        if ses.data_dir().exists():
            _io.rmtree(ses.data_dir())
            removed.append(str(ses.data_dir()))
        if managed:
            ctl("daemon-reload")
        _out(args, {"removed": removed}, "kaldırıldı:\n" + "\n".join(removed) if removed else "kurulu değil")
        return 0
    # kur: sanal ortam + torch (CPU) + ema-lightning + sunucu dosyası + ayar + servis. Sistem Python'una paket kurulmaz.
    py = args.python or sys.executable
    venv = ses.data_dir() / "venv"
    vpy = venv / "bin" / "python"
    server = ses.data_dir() / "ses_sunucu.py"
    print("bellek ses: EMA Lightning (Apache-2.0, 8,6M parametre, yalnız Türkçe, tek ses). CPU torch + model ~0,5 GB iner; "
          "sunucu ~0,5 GB RAM tutar.", file=sys.stderr)
    steps = []
    if not vpy.exists():
        steps.append([py, "-m", "venv", str(venv)])
    steps += ses.install_steps(str(vpy))
    for cmd in steps:
        print("bellek ses: " + " ".join(cmd[:5]) + (" …" if len(cmd) > 5 else ""), file=sys.stderr, flush=True)
        if subprocess.run(cmd).returncode != 0:
            print("bellek ses: kurulum adımı başarısız; ayar yazılmadı", file=sys.stderr)
            return 1
    ses.data_dir().mkdir(parents=True, exist_ok=True)
    shutil.copy2(Path(__file__).resolve().parent / "edge" / "ses_sunucu.py", server)
    new = {"enabled": True, "python": str(vpy), "server": str(server), "port": port, "installed": utcnow()}
    ses.config_path().parent.mkdir(parents=True, exist_ok=True)
    ses.config_path().write_text(json.dumps(new, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="")
    manual = f"{vpy} -I {server} --port {port}"
    if args.servissiz or not systemctl:
        txt = f"seslendirme kuruldu; servis kurulmadı. Elle başlatmak için: {manual}"
    else:
        ses.unit_path().parent.mkdir(parents=True, exist_ok=True)
        hata_bildir = (ses.unit_path().parent / "hata-bildir@.service").is_file()
        ses.unit_path().write_text(ses.unit_text(str(vpy), str(server), port, hata_bildir=hata_bildir),
                                   encoding="utf-8", newline="")
        ctl("daemon-reload")
        ok = ctl("enable", "--now", ses.SERVICE) == 0 and ctl("restart", ses.SERVICE) == 0
        txt = ("seslendirme kuruldu; servis açıldı (oturum açılışında kendiliğinden başlar)" if ok
               else f"seslendirme kuruldu ama servis başlatılamadı (systemctl --user status {ses.SERVICE}); elle: {manual}")
    txt += "\nOpenChamber → Ayarlar → Ses: " + "; ".join(f"{k}: {v}" for k, v in ses.openchamber_fields(port).items())
    _out(args, new, txt)
    return 0


def cmd_serve(args) -> int:
    from .edge import serve
    root = find_vault(args.vault)
    try:
        serve.ensure_token(root)
    except serve.TokenError as e:
        print(f"bellek serve: belirteç reddedildi: {e}", file=sys.stderr)
        return 2
    print(f"bellek serve: http://127.0.0.1:{args.port}  (token: {serve.token_path(root)})", flush=True)
    serve.serve(root, args.port)
    return 0


def cmd_advise(args) -> int:
    from .edge import advisor
    root = find_vault(args.vault)
    conn = index.connect(root)
    try:
        st = index.validity(conn).get(args.id)
    finally:
        conn.close()
    if st == "forgotten":
        print("bellek: unutulmuş kayıt danışmana gönderilmez (S-58)", file=sys.stderr)
        return 1
    meta, body, _ = vault.read_note(root, args.id)
    if meta.get("visibility") == "private":
        print("bellek: private kayıt danışmana gönderilmez", file=sys.stderr)
        return 1
    quotes = [q for q in [(meta.get("source") or {}).get("quote") or ""] if q] or [body[:2000]]
    _out(args, advisor.advise(meta["text"], quotes))
    return 0


def cmd_backfill(args) -> int:
    from . import backfill
    root = find_vault(args.vault)
    d = Path(args.dir).expanduser() if args.dir else None
    if d is None:
        base = Path.home() / ".claude" / "projects"
        d = base / re.sub(r"[^A-Za-z0-9]", "-", str(Path(os.getcwd()).resolve()))
    res = backfill.run(root, d, now=utcnow(), dry_run=args.dry_run,
                       scope_of=lambda cwd: projects.resolve_scope(root, cwd))
    _out(args, res, None)
    return 0 if not res.get("rejected") else EXIT_REJECTED


def cmd_install(args) -> int:
    from .hosts import install
    from . import vcs
    root = find_vault(args.vault)
    pre = _guard_pre(root)
    host_writes = (*sorted(vcs.HOST_SET), *vcs.HOST_KEY_FILES)
    if args.refresh:
        hosts = list(args.host) if args.host else install.installed_hosts(root)
        done = install.refresh_hosts(root, hosts)
        # Tazeleme bu motorun şablonlarıdır; politikanın eksik varsayılan korumaları da bu motorundur
        # (`bellek update` bunu YENİ motorla çalıştırır).
        if vault.ensure_policy(root)["added"]:
            done.append(str(root / vcs.POLICY_FILE))
        if vcs.is_repo(root) and vcs.ensure_ignores(root):  # `*.bak.*` vb. eksik dışlama satırları
            done.append(str(root / ".gitignore"))
        if vcs.is_repo(root) and vcs.ensure_attributes(root):  # `log/*.jsonl merge=union` (S-59)
            done.append(str(root / ".gitattributes"))
        # seed=False: `update`'i yürüten motor taban kaydını bilmiyorsa (0.7.0 öncesi) kayıt burada doğmaz;
        # yoksa o motorun ardından attığı motor commit'i "motor dışı" sayılırdı (vcs._sync_locked).
        _engine_commit(root, utcnow(), "bellek: host dosyaları tazelendi", pre,
                       (*host_writes, vcs.POLICY_FILE, vcs.LAUNCHER_FILE, *vcs.SKILL_WRITES), seed=False)
        if args.json:
            print(json.dumps(done, ensure_ascii=False))
        else:
            print(f"kontrol edildi: {', '.join(hosts) or 'kurulu host yok'} · değişen {len(done)} dosya")
        return 0
    if not args.host:
        print("bellek install: --host ya da --refresh gerekli", file=sys.stderr)
        return 2
    for h in args.host:
        for p in install.install(h, root, global_bridge=args.global_bridge, uninstall=args.uninstall, portable=args.portable):
            print(("kaldırıldı" if args.uninstall else "kuruldu") + f": {h} → {p}")
    if "codex" in args.host and not args.uninstall:
        print("not: Codex kanca dosyası değişince Codex içinde /hooks ile güven onayı gerekir")
    _engine_commit(root, utcnow(), f"bellek: install {' '.join(args.host)}" + (" --uninstall" if args.uninstall else ""),
                   pre, host_writes)
    return 0


def cmd_import(args) -> int:
    from . import importer
    root = find_vault(args.vault) if not args.dry_run else (Path(args.vault) if args.vault else Path("."))
    now = utcnow()
    res = importer.run(Path(args.old), root, now=now, dry_run=args.dry_run, companion=args.companion)
    if not args.dry_run:
        _autocommit(root, now, f"bellek: içe aktarma {Path(args.old).name}")
    _out(args, res, None)
    return 0 if not res.get("rejected") else EXIT_REJECTED


def cmd_export(args) -> int:
    root = find_vault(args.vault)
    from . import frontmatter
    conn = index.connect(root)
    try:
        st = index.validity(conn)
    finally:
        conn.close()
    bozuk = 0
    for p in index.note_paths(root):
        try:
            meta, body = frontmatter.parse(p.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, frontmatter.FrontmatterError) as e:
            print(f"bellek: {p.name} dışa aktarılamadı ({type(e).__name__}); atlandı", file=sys.stderr)
            bozuk += 1
            continue
        if st.get(meta.get("id")) == "forgotten":  # unutulan metin dışa da sızmaz (S-58)
            continue
        print(json.dumps({**meta, "body": body}, ensure_ascii=False, sort_keys=True))
    return 1 if bozuk else 0


def _autocommit(root: Path, now: str, message: str) -> dict:
    from . import vcs
    return vcs.commit(root, now, message)


def _guard_pre(root: Path) -> list[str]:
    """Motor komutundan ÖNCE şüpheli görünen korumalı yollar: komutun commit'i bunları aklamaz."""
    from . import vcs
    return vcs.guarded_paths(root) if vcs.is_repo(root) else []


def _engine_commit(root: Path, now: str, message: str, pre: list[str], wrote, seed: bool = True) -> dict:
    """Motor komutunun kendi yazdığı korumalı yolları (`wrote`, komuttan önce şüpheli olanlar hariç)
    commit'e alır. Kendi commit'ini atmayan komutun yazımı tur sonunda kurcalama sayılırdı."""
    from . import vcs
    return vcs.commit(root, now, message, trusted=vcs.trust_except(wrote, pre), seed=seed)


def _policy_report(root: Path) -> str:
    try:
        gaps = gate.policy_gaps(gate.load_policy_file(root))
    except (OSError, ValueError) as e:
        return f"policy.json okunamadı ({type(e).__name__}); kapı her düzenlemeyi reddeder"
    parts = []
    if gaps["missing"]:
        parts.append(f"eksik varsayılan koruma: {gaps['missing']}")
    if gaps["looser"]:
        parts.append("gevşetilmiş eksen (DOKUNULMADI; kapı varsayılanı uygular, doctor HATA verir): "
                     + ", ".join(f"{a}={f} (varsayılan {d})" for a, (f, d) in gaps["looser"].items()))
    return "; ".join(parts)


def cmd_commit(args) -> int:
    from . import vcs
    root = find_vault(args.vault)
    if not vcs.is_repo(root):
        print("bellek: vault bir git deposu değil (`bellek git init` ile başlat)", file=sys.stderr)
        return 1
    from .locking import WriteLock
    now = utcnow()
    if args.onayla:
        return _commit_approve(args, root, now)
    if args.geri_al:
        return _commit_restore(args, root)
    try:
        with WriteLock(root / ".locks" / "write.lock"):
            res = vcs.commit(root, now, args.message or f"bellek: {now}")
    except LockBusy:
        return EXIT_LOCK
    _out(args, res, (res.get("commit") or res["reason"]) + _excluded_text(res))
    return 0 if res["committed"] or res["reason"] == "clean" else 1


def _excluded_text(res: dict) -> str:
    """Commit dışı bırakılan yollar (metin çıktısı); gizli bilgide yalnız desen adı/kural, değer asla."""
    rows = [*((p, "elle değişmiş not") for p in res.get("tampered") or ()),
            *((p, "log karşılığı yok") for p in res.get("unlogged") or ()),
            *(res.get("guarded") or ()), *(res.get("secret") or ())]
    if not rows:
        return ""
    return "\ncommit dışı kaldı: " + "; ".join(f"{json.dumps(p, ensure_ascii=False)} ({why})" for p, why in rows[:10]) \
        + (f" (+{len(rows) - 10})" if len(rows) > 10 else "") + " — bilerek yaptıysan `bellek commit --onayla <yol>`"


def _commit_restore(args, root: Path) -> int:
    """Doctor'un ya da Stop'un gösterdiği şüpheliyi geri alır; ajan da çalıştırabilir (geri almak güvenlidir: yol
    yalnız güvenilen içeriğe döner, geçmiş silinmez). Önceden önerilen `git checkout`/`git revert` kabuk kapısında
    engelliydi, ajan kendi hatasını geri alamıyordu.
    - Commit'lenmemiş değişiklik: korumalı yol ya da elle değişmiş not HEAD'deki hâline döner (HEAD'de yoksa silinir).
    - Commit'lenmiş bulgu (S-140): açık motor dışı commit kaydındaki yol ya da HEAD'de köken satırıyla tutmayan not
      (D14) güvenilen içeriğe döner (not: köken satırıyla tutan sürüm; korumalı/gizli yol: güvenilen taban), günlüğe
      `geri_al` satırı düşer ve motorun kendi commit'iyle işlenir. Bulgulu commit'in yarım kalmış revert'i önce
      bırakılır; başka bir yarım revert varsa hiçbir şeye dokunulmaz.
    Günlük geri alınmaz: işlenmemiş meşru satırları da silerdi (`git diff` ile incelenir)."""
    import subprocess
    from . import vcs
    from .locking import WaitLock, WriteLock
    want = [x.strip().strip("/") for x in args.geri_al]
    now = utcnow()
    try:
        hist = vcs.history_check(root)
        plan, refused_c = vcs.restore_plan(root, want, hist)
        rv = vcs.revert_in_progress(root)
        if rv:
            flagged = {e["path"] for e in hist if e["kind"] != vcs.TABAN} | {it["path"] for it in plan}
            touched = set(vcs.commit_paths(root, rv))
            if not touched or not touched <= flagged:
                print(f"bellek: yarım kalmış `git revert {rv[:12]}` bulgulu bir commit'in revert'i değil; hiçbir şeye "
                      "dokunulmadı. Kullanıcı terminalde `git revert --continue` ya da `git revert --abort` ile bitirir",
                      file=sys.stderr)
                return 1
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        print(f"bellek: {e}", file=sys.stderr)
        return 1
    planned = [it["path"] for it in plan]
    skip = set(planned) | {p for p, _ in refused_c}
    done, refused, res, still = [], [], None, []
    try:
        with WriteLock(root / ".locks" / "write.lock"):
            if rv:
                vcs.abort_revert(root)
            sus = vcs.working_suspects(root)
            cand = [p for p in (*(p for p, _ in sus["guarded"]), *sus["modified"]) if p not in skip]
            with WaitLock(root / ".locks" / "git.lock", timeout=vcs._lock_wait()):
                for w in want:
                    match = (lambda p: p == w or p.startswith(w + "/"))
                    hit = [p for p in cand if match(p) and vcs.guard_class(p) != "log"]
                    if not hit:
                        if not any(match(p) for p in skip):
                            refused.append(w)
                        continue
                    for p in hit:
                        if vcs._git(root, "cat-file", "-e", f"HEAD:{p}").returncode == 0:
                            r = vcs._git(root, "checkout", "HEAD", "--", p)
                            if r.returncode != 0:
                                print(f"bellek: {p} geri alınamadı: {(r.stderr or r.stdout).strip()[:200]}",
                                      file=sys.stderr)
                                refused.append(p)
                                continue
                        else:
                            (root / p).unlink(missing_ok=True)
                        done.append(p)
            if plan:
                vcs.apply_restore(root, plan)
                try:
                    pol_hash = gate.policy_sha256(root)
                except (OSError, ValueError):
                    pol_hash = "unavailable"
                for it in plan:
                    audit.log_event(root, now, {"turn_id": f"geri-al-{now}", "op": "geri_al", "id": f"geri_al:{it['path']}",
                                                "path": it["path"], "content_hash": "-", "policy_sha256": pol_hash,
                                                "reason": f"commit {it['commit'][:12]}: {it['reason']}"})
                audit.count(root, now, "manual_interventions", kind="geri_al", value=len(plan))
                res = vcs.commit(root, now, args.message or f"bellek: motor dışı değişikliği geri al {' '.join(planned)}",
                                 restored=tuple(it["path"] for it in plan if it["rev"] and it["path"].startswith(
                                     vcs.IMMUTABLE_DIRS)),
                                 deleted=tuple(it["path"] for it in plan if not it["rev"]))
    except LockBusy:
        return EXIT_LOCK
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        print(f"bellek: geri alınamadı: {e}", file=sys.stderr)
        return 1
    if plan:
        open_now = {e["path"] for e in vcs.history_check(root) if e["kind"] != vcs.TABAN}
        still = [it["path"] for it in plan if it["path"] in open_now or not vcs.restore_landed(root, it)]
    ok = (not plan or (res or {}).get("committed")) and not still
    refused_all = [*refused, *(p for p, _ in refused_c)]
    lines = [f"geri alındı: {' '.join(done + planned)}" if done or planned else "geri alınan yok"]
    if res:
        lines.append(f"commit: {res.get('commit') or res.get('reason')}" + _excluded_text(res))
    if still:
        lines.append(f"hâlâ açık: {' '.join(still)}")
    lines += [f"atlandı: {p} ({why})" for p, why in refused_c]
    if refused:
        lines.append(f"şüpheli değil ya da geri alınamaz (günlük: `git diff` ile incele), atlandı: {' '.join(refused)}")
    _out(args, {"restored": done + planned, "refused": refused_all, "commit": (res or {}).get("commit"),
                "revert_aborted": rv, "open": still}, "\n".join(lines))
    return 0 if (done or planned) and ok and not refused_all else 1


def _commit_onay_metni(root: Path, ok: list, sus: dict, past: list) -> str:
    import subprocess
    satirlar = []
    for w in ok:
        neden = [why for p, why in sus.items() if p == w or p.startswith(w + "/")]
        neden += [f"commit {e['commit'][:12]}: {e['reason']}" for e in past
                  if e["path"] == w or e["path"].startswith(w + "/")]
        satirlar.append(f"• {w}: {'; '.join(neden)[:300] or '-'}")
    try:
        fark = subprocess.run(["git", "-C", str(root), "diff", "--stat", "HEAD", "--", *ok], capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        fark = ""
    return ("bellek, korumalı/şüpheli değişikliği commit'e almak için onay istiyor:\n\n" + "\n".join(satirlar)
             + (f"\n\nDeğişiklik özeti:\n{fark[-1500:]}" if fark else "")
             + "\n\nBilerek yaptıysanız onaylayın; bilmiyorsanız reddedin.")


def _commit_duzeyi(sus: dict, past: list) -> str:
    """Onay/izin sisteminin kendisi (politika, motor, başlatıcı, kanca, ajan yapılandırması) PIN; gerisi tek dokunuş."""
    from . import duzey, vcs
    yollar = [*sus, *(e["path"] for e in past)]
    return duzey.PIN if any(vcs.guard_class(p) not in (None, "log") for p in yollar) else duzey.DUGME


def _commit_uzak_onay(root: Path, now: str, ok: list, sus: dict, past: list, kimlik) -> bool:
    """S-139/S-142: Telegram düğmesi uzak onay açıksa yetmez; bellek'in kendi gönderdiği onay düğmesi istenir. Uzak onay
    kurulmamışsa eski tek düğmeli kanal aynen çalışır (geri uyumluluk)."""
    import subprocess
    from . import uzakonay
    if not uzakonay.etkin():
        if os.path.lexists(uzakonay.AYAR_YOLU):  # kurulu ama güvenilmez: tek düğmeli kanala sessizce düşme
            print(f"bellek: {uzakonay.AYAR_YOLU} güvenilir değil; Telegram'dan commit onayı reddedildi",
                  file=sys.stderr)
            return False
        if not uzakonay._ilk_ad_alani():  # ayar burada gizlenmiş olabilir: "dosya yok" güvenilir bilgi değil
            print("bellek: süreç ilk kullanıcı ad alanında değil (ya da doğrulanamadı), uzak onayın kurulu olup "
                  "olmadığı bilinemiyor; Telegram'dan commit onayı reddedildi", file=sys.stderr)
            return False
        return True
    metin = _commit_onay_metni(root, ok, sus, past)
    try:
        onay_ = uzakonay.sor("bellek — commit onayı", metin,
                             {"tur": "commit_onayla", "yollar": ok, "kimlik": str(kimlik),
                              "duzey": _commit_duzeyi(sus, past)}, root=root)
    except (uzakonay.UzakOnayError, OSError) as e:
        print(f"bellek: uzak onay sorulamadı: {e}", file=sys.stderr)
        return False
    if not onay_:
        print("bellek: commit onayı Telegram'da verilmedi (ret ya da süre doldu)", file=sys.stderr)
        audit.count(root, now, "gate_blocked", reason="approve_channel_remote_denied")
    return onay_


def _ozetler(root: Path, yollar: list[str]) -> dict:
    import hashlib
    out = {}
    for y in yollar:
        try:
            out[y] = hashlib.sha256((root / y).read_bytes()).hexdigest()
        except OSError:
            out[y] = None
    return out


def _bas(root: Path) -> str | None:
    """HEAD'deki ağaç (kimlik): onay beklenirken geçmişe giren değişiklik görülsün. Günlük commit'i de ağacı değiştirir;
    yalnız not ve korumalı yollar karşılaştırılır."""
    from . import vcs
    r = vcs._git(root, "ls-tree", "HEAD", "--", "notes", "policy.json", "bellek", ".bellek", ".claude", ".git")
    return r.stdout if r.returncode == 0 else None


def _commit_approve(args, root: Path, now: str) -> int:
    """Kullanıcının BİLEREK yaptığı değişikliği commit'e alır: korumalı yapılandırma (politika, günlük, motor,
    kanca, başlatıcı), gizli bilgi taşıyan/taranamayan dosya, motor dışı commit'in HEAD'e soktuğu şüpheli ve
    `taban` (HEAD'in geçmişinde olmayan güvenilen taban: yeni tabanı kabul). Kararı her zaman kullanıcı verir: kendi
    terminali, Run düğmesi, Telegram ya da ajan istediğinde açılan onay sorusu (S-144; yapılandırma dosyasında PIN).
    Notlar: commit'lenmiş D14 bulgusu onaylanabilir (HEAD'deki sürüm günlüğe `adopt` satırıyla yeni köken olur);
    commit'lenmemiş not değişikliği onaylanmaz (`--geri-al`), yeni not `doctor --adopt` ile benimsenir."""
    from . import vcs
    from .locking import WriteLock
    kanal = getattr(args, "kanal", None)
    if kanal:
        # Etkileşimsiz insan kanalı (Telegram Çalıştır + onay düğmesi): öneri kanalıyla aynı çıta. Ajan ortamında ya
        # da ajan atası varken RET; ajan kabuğundan kanal bayrağı kabuk kapısında da RET edilir.
        if _agent_env() or _agent_ancestor():
            print("bellek: --onayla için Telegram kanalı ajan oturumundan kullanılamaz", file=sys.stderr)
            audit.count(root, now, "gate_blocked", reason="approve_channel_agent")
            return 1
        if not str(getattr(args, "kimlik", "") or "").isdigit():
            print("bellek: kanal için sayısal --kimlik gerekir", file=sys.stderr)
            return 2
    want = [x.strip().strip("/") for x in args.onayla]
    try:
        hist = vcs.history_check(root)
        bekleyen = set(vcs.tampered(root))
        hist = [e for e in hist if e["path"] not in bekleyen]  # çalışma ağacında ayrıca değişmiş not: önce geri al
        hist += [e for e in vcs.committed_d14(root, want) if e["path"] not in {h["path"] for h in hist} | bekleyen]
        sus = dict(vcs.guarded(root))
        sus.update((p, why) for p, why in vcs.secret_suspects(root, skip=list(sus))
                   if not p.startswith(vcs.IMMUTABLE_DIRS))
    except RuntimeError as e:
        print(f"bellek: {e}", file=sys.stderr)
        return 1
    ok, refused, trusted, past = [], [], [], []
    for w in want:
        hit = [p for p in sus if p == w or p.startswith(w + "/")]
        old = [e for e in hist if e["path"] == w or e["path"].startswith(w + "/")]
        (ok if hit or old else refused).append(w)
        trusted += [p for p in hit if p not in trusted]
        past += [e for e in old if e not in past]
    notes = [w for w in refused if w.startswith(vcs.IMMUTABLE_DIRS) or w + "/" == vcs.IMMUTABLE_DIRS[0]]
    if notes:
        # [@z6fk]: commit'lenmiş not bulgusu onaylanabilir; çalışma ağacındaki değişiklik onaylanmaz (D14).
        print(f"bellek: bu notlarda onaylanacak commit'lenmiş bulgu yok: {notes} — commit'lenmemiş not değişikliğini "
              "`bellek commit --geri-al <yol>` geri alır; düzeltme `bellek write --supersedes <id>` ile yeni kayıttır",
              file=sys.stderr)
    if not ok:
        print(f"bellek: onaylanacak şüpheli yol yok: {refused}", file=sys.stderr)
        return 1
    secili = {p: sus[p] for p in trusted}
    if kanal:
        if not _commit_uzak_onay(root, now, ok, secili, past, getattr(args, "kimlik", "")):
            return 1
    elif not (_interactive_human() or _opencode_user_shell()):
        once = _ozetler(root, trusted), _bas(root)
        if not _insan_onayi(root, now, "bellek — commit onayı", "Ajan şunu soruyor: "
                            + _commit_onay_metni(root, ok, secili, past),
                            {"tur": "commit_onayla", "yollar": ok, "duzey": _commit_duzeyi(secili, past)},
                            "--onayla yalnız kullanıcıdan çalışır (etkileşimli terminal, OpenChamber Run düğmesi ya da "
                            "Telegram); ajan oturumundan reddedildi", "approve_non_interactive"):
            return 1
        if (_ozetler(root, trusted), _bas(root)) != once:
            print("bellek: onay beklenirken içerik değişti; commit atılmadı, yeniden iste", file=sys.stderr)
            return 1
        now = utcnow()
    try:
        pol_hash = gate.policy_sha256(root)
    except (OSError, ValueError):
        pol_hash = "unavailable"
    closed = vcs.approve_history(root, [e["path"] for e in past]) if past else []
    closed += [e for e in past if e not in closed and e["kind"] == vcs.D14]
    from . import doctor
    for e in {e["path"]: e for e in closed if e["path"].startswith(vcs.IMMUTABLE_DIRS)}.values():
        if not doctor.kabul_et(root, e["path"], now, e["reason"]):
            print(f"bellek: {e['path']} yeni köken olarak yazılamadı (not yok ya da geçersiz)", file=sys.stderr)
    # İz: kim neyi neden onayladı (günlüğe eklenir, aynı commit'e girer). Neden yalnız desen adı/kuraldır.
    for p, why in [*((p, sus[p]) for p in trusted), *((e["path"], f"commit {e['commit'][:12]}: {e['reason']}")
                                                     for e in closed)]:
        audit.log_event(root, now, {"turn_id": f"onay-{now}", "op": "onay", "id": f"onay:{p}", "path": p,
                                    "content_hash": "-", "policy_sha256": pol_hash, "reason": why})
    audit.count(root, now, "manual_interventions", kind="onay", value=len(trusted) + len(closed))
    # Onay satırları günlüğe EKLENDİ: günlük dosyası da bu commit'e girer (kendi önekini korur).
    try:
        with WriteLock(root / ".locks" / "write.lock"):
            res = vcs.commit(root, now, args.message or f"bellek: kullanıcı onayı {' '.join(ok)}", trusted=trusted)
    except LockBusy:
        return EXIT_LOCK
    _out(args, {**res, "approved": ok, "refused": refused},
         (res.get("commit") or res["reason"]) + (f"\nonaylandı: {' '.join(ok)}" if ok else "")
         + (f"\nşüpheli değil, atlandı: {' '.join(refused)}" if refused else "") + _excluded_text(res))
    return 0 if res["committed"] and not refused else 1


def cmd_devret(args) -> int:
    """Kullanıcı istediğinde işi öteki CLI'ye ver; sonucu yazdır, devri hafızaya kaydet."""
    from .hosts import devir
    if args.review:
        return _devret_review(args)
    root = find_vault(args.vault)
    task = " ".join(args.gorev)
    if not task.strip():
        print("bellek devret: görev metni gerekli", file=sys.stderr)
        return 2
    try:
        res = devir.run(args.to, task, cwd=Path(args.cwd).expanduser() if args.cwd else Path.cwd(),
                        model=args.model, mode=args.mode, resume=args.devam, timeout=args.timeout)
    except devir.DevirError as e:
        print(f"bellek devret: {e}", file=sys.stderr)
        return 2
    rec = None
    if not args.no_record:
        now = utcnow()
        try:
            (w,) = vault.write_retry(root, [devir.episode_draft(res, task, _scope(args, root))], now=now,
                                     turn_id=f"devir-{now}", session=getattr(args, "session", "") or "")
            rec = w.id if w.status == "written" else None
            if w.status == "written":
                _autocommit(root, now, f"bellek: devir {res.source} → {res.to} {w.id}")
            elif w.status == "rejected":
                print(f"bellek: devir kaydı yazılmadı ({w.reason})", file=sys.stderr)
        except LockBusy:
            print("bellek: devir kaydı yazılamadı (kilit meşgul)", file=sys.stderr)
    cont = f'./bellek devret --to {res.to} --devam {res.session} "..."' if res.session else "-"
    d = {"to": res.to, "from": res.source, "ok": res.ok, "result": res.text, "session": res.session,
         "exit_code": res.exit_code, "seconds": round(res.seconds, 1), "record": rec, "continue": cont, **res.extra}
    model = res.extra.get("model") or "?"
    warn = ""
    if res.extra.get("model_ok") is False:
        warn = f"\nUYARI: istenen model {args.model}, çalışan model {model}"
        print(f"bellek devret: istenen model {args.model}, çalışan {model}", file=sys.stderr)
    _out(args, d, f"{res.text}\n\n— devir {res.source} → {res.to} · {'tamam' if res.ok else 'BAŞARISIZ'} · "
                  f"model {model} · {res.seconds:.0f} sn · kayıt {rec or '-'} · sürdür: {cont}{warn}")
    return 0 if res.ok else 1


def _devret_review(args) -> int:
    """`devret --review`: tanım + diff + test çıktısıyla taze bağlamlı, salt okunur inceleme (P2-7). Oturum geçmişi ve
    hafıza kartı gitmez. Çıkış: 0 PASS; 1 FAIL, inceleyici çalışmadı ya da hüküm satırı yok; 2 kullanım hatası."""
    from . import inceleme
    from .hosts import devir
    root = find_vault(args.vault)

    def hata(msg: str) -> int:
        print(f"bellek devret --review: {msg}", file=sys.stderr)
        return 2

    if args.mode == "yaz":
        return hata("inceleme yalnız salt okunurdur (--mode yaz verilemez)")
    if args.devam:
        return hata("taze bağlam: --devam verilemez (inceleme yeni oturumda başlar)")
    if args.test and args.test_output:
        return hata("--test ya da --test-output, ikisi birden değil")
    proj = Path(args.dir or args.cwd or os.getcwd()).expanduser().resolve()
    if not proj.is_dir():
        return hata(f"proje klasörü yok: {proj}")
    task = " ".join(args.gorev).strip()
    try:
        spec = Path(args.spec).expanduser().read_text(encoding="utf-8", errors="replace") if args.spec else task
        if args.spec and task:
            spec = f"{spec.rstrip()}\n\n{task}"
        diff = inceleme.collect_diff(proj, args.diff)
        if not diff.text.strip():
            return hata(f"incelenecek değişiklik yok ({diff.range}); --diff <aralık> ver")
        tests = (inceleme.run_tests(args.test, proj) if args.test else
                 inceleme.read_tests(Path(args.test_output).expanduser()) if args.test_output else None)
        prompt = inceleme.build_prompt(spec, diff, tests)
    except OSError as e:
        return hata(f"--spec okunamadı: {e}")
    except inceleme.IncelemeError as e:
        return hata(str(e))
    try:
        res = devir.run(args.to, spec, cwd=proj, model=args.model, mode="oku", timeout=args.timeout,
                        allow_self=True, prompt=prompt, fresh=True)
    except devir.DevirError as e:
        return hata(str(e))
    verdict = inceleme.parse_verdict(res.text) if res.ok else None
    rec = None
    if not args.no_record:
        now = utcnow()
        try:
            (w,) = vault.write_retry(root, [inceleme.episode_draft(res, spec, diff, tests, verdict, _scope(args, root))],
                                     now=now, turn_id=f"devir-{now}", session=getattr(args, "session", "") or "")
            rec = w.id if w.status == "written" else None
            if w.status == "written":
                _autocommit(root, now, f"bellek: inceleme {res.source} → {res.to} {verdict or '-'} {w.id}")
            elif w.status == "rejected":
                print(f"bellek: inceleme kaydı yazılmadı ({w.reason})", file=sys.stderr)
        except LockBusy:
            print("bellek: inceleme kaydı yazılamadı (kilit meşgul)", file=sys.stderr)
    model = res.extra.get("model") or "?"
    d = {"review": True, "verdict": verdict, "to": res.to, "from": res.source, "ok": res.ok, "result": res.text,
         "session": res.session, "exit_code": res.exit_code, "seconds": round(res.seconds, 1), "record": rec,
         "diff_range": diff.range, "files": diff.files, "prompt_chars": len(prompt),
         "tests_exit_code": tests.exit_code if tests else None, **res.extra}
    tail = ("hüküm satırı yok: çıktıyı kendin oku, sonucu doğrulanmamış say" if res.ok and not verdict
            else "inceleyici çalışmadı" if not res.ok else "bulguları doğrula; inceleyicinin söylediği olarak aktar")
    _out(args, d, f"{res.text}\n\n— inceleme {res.source} → {res.to} · hüküm {verdict or '-'} · diff {diff.range} "
                  f"({len(diff.files)} dosya) · model {model} · {res.seconds:.0f} sn · kayıt {rec or '-'} · {tail}")
    return 0 if verdict == "PASS" else 1


def cmd_git(args) -> int:
    from . import vcs
    root = find_vault(args.vault)
    now = utcnow()
    if args.op == "init":
        res = vcs.init(root, now)
        _out(args, res, f"git takibi açık: {res['repo']}" + (f" · commit {res['commit']}" if res.get("commit") else ""))
        return 0
    if not vcs.is_repo(root):
        _out(args, {"repo": False}, "git takibi kapalı (`bellek git init`)")
        return 1
    if args.op == "remote":
        from . import senkron
        if not _interactive_human():
            print("bellek: uzak depo adresi yalnız etkileşimli terminalden yazılır (ajan oturumundan reddedildi)",
                  file=sys.stderr)
            return 1
        if not args.url:
            print("bellek: `bellek git remote <adres>` (adres: https://… ya da git@host:depo.git)", file=sys.stderr)
            return 1
        try:
            res = senkron.set_remote(root, args.url, args.name)
        except senkron.SyncError as e:
            print(f"bellek: {e}", file=sys.stderr)
            return 1
        # S-151: adresi kullanıcı kendi terminalinden değiştirdi: eski sabit hedef silinir, ilk gönderimde yenisi
        # sabitlenir.
        res["sabit_hedef_silindi"] = senkron.hedef_sil(root)
        _out(args, res, f"uzak: {res['remote']} → {res['url']}\nUYARI: {res['uyari']}")
        return 0
    try:
        pend = vcs.pending(root)
    except RuntimeError as e:
        print(f"bellek: {e}", file=sys.stderr)
        return 1
    log = vcs._git(root, "log", "--oneline", "-5").stdout.strip()
    _out(args, {"repo": True, "pending": pend, "log": log.splitlines()},
         f"commit edilmemiş: {len(pend)}\n{log}")
    return 0


def cmd_sync(args) -> int:
    """Çok cihazlı senkron (S-59). Gönderim YALNIZ etkileşimli terminalde; onaylıysa otomatik modda (S-61)."""
    from . import senkron
    root = find_vault(args.vault)
    human = _interactive_human()
    if getattr(args, "aralik", None) is not None and getattr(args, "zamanlayici", None) != "kur":
        # `--aralik` yalnız zamanlayıcı kurarken anlamlı; tek başına verilince sessizce tam senkron koşmasın.
        print("bellek sync: --aralik yalnız --zamanlayici kur ile kullanılır", file=sys.stderr)
        return 2
    if getattr(args, "zamanlayici", None):
        return _sync_zamanlayici(args, root, human)
    if getattr(args, "zamanli", False):
        # Yönetici zamanlayıcısı (S-128): yalnız dallı modda ve yalnız yönetici cihazda çalışır; başka yerde sessiz.
        from . import vcs as _vcs
        cd = _vcs.cihaz_durumu(root)
        if cd["mod"] != _vcs.MOD_DALLI or cd["rol"] != _vcs.ROL_YONETICI:
            return 0
        args.otomatik = True
    if (not human and not args.kontrol and not args.no_push and not getattr(args, "otomatik", False)
            and senkron.otomatik_etkin(root)):
        # 0.95.0: etkileşimsiz ortam (ajan, zamanlayıcı, servis) TTY aranmadan otomatik yoldan gönderir:
        # private doğrulaması + fast-forward; ayar `senkron.otomatik=false` ile açıkça kapatılmadıkça.
        args.otomatik = True
        args.gecikme = 0
        args._elle_oto = True
    if getattr(args, "otomatik", False):
        gecikme = max(0, min(int(getattr(args, "gecikme", 0) or 0), 600))
        if gecikme:
            import time as _time
            _time.sleep(gecikme)
            try:
                st = senkron.load_state(root)
                st["son_tetik"] = utcnow()
                senkron.save_state(root, st)
            except OSError:
                pass
        _cihaz_yedek_oto(root)
        try:
            senkron.kilit_al(root, utcnow())
            res = senkron.run_auto(root, utcnow(), remote=args.remote)
        except senkron.SyncError as e:
            print(f"bellek sync --otomatik: {e}", file=sys.stderr)
            return 1
        finally:
            senkron.kilit_birak(root)
        if res.get("ok"):
            _isler_sonrasi(root)
        if args.json:
            _out(args, res)
        elif not res.get("ok"):
            print(f"bellek sync --otomatik: {res.get('push_hata') or res.get('push_engellendi') or 'başarısız'}",
                  file=sys.stderr)
        elif getattr(args, "_elle_oto", False):
            print("senkron: " + ("gönderildi" if res.get("push") else res.get("gonderim_gereksiz") or "güncel")
                  + f" · {res.get('remote', '')}/{res.get('branch', '')}")
        return 0 if res.get("ok") else 1
    if not args.kontrol:
        _cihaz_yedek_oto(root)
    try:
        res = senkron.run(root, utcnow(), kontrol=args.kontrol, push=human and not args.no_push,
                          remote=args.remote)
    except senkron.SyncError as e:
        print(f"bellek sync: {e}", file=sys.stderr)
        return 1
    if args.kontrol:
        _out(args, res, f"kontrol: {res.get('yapilacak')} · uzak {res['remote']}/{res['branch']}\n"
                        f"UYARI: {res['uyari']}")
        return 0
    lines = [f"senkron: {res['remote']}/{res['branch']} · "
             + ("birleştirildi" if res.get("merge") else "getirilecek yeni commit yok")]
    if res.get("mod") == "dalli":
        lines.append(f"cihaz dalları: rol {res.get('rol')} · gönderim hedefi {res.get('gonderim_hedefi')}"
                     + (f" · birleşen: {', '.join(res['birlesen_dallar'])}" if res.get("birlesen_dallar") else ""))
        if res.get("rol_degisti"):
            lines.append(res["rol_degisti"])
        if res.get("tutulan_yollar"):
            lines.append("cihaz dallarından gelen yöneticiye ait değişiklik alınmadı: "
                         + "; ".join(f"{e['dal']}: {e['yol']}" for e in res["tutulan_yollar"][:5]))
        if res.get("geri_donen_yollar"):
            lines.append("yönetici bu cihazın değişikliğini ana dala almadı; ana dalın sürümüne dönüldü: "
                         + ", ".join(res["geri_donen_yollar"][:5])
                         + " — istiyorsan değişikliği yönetici cihazda yap (politika için insan onayıyla)")
        if res.get("korunan_yollar"):
            lines.append("yönetici bu cihazın önceki değişikliğini almamıştı; bu cihazın yeni değişikliği korundu "
                         "ama ana dala yine alınmayacak: " + ", ".join(res["korunan_yollar"][:5])
                         + " — istiyorsan değişikliği yönetici cihazda yap (politika için insan onayıyla)")
    if res.get("bulgu_sayisi"):
        lines.append(f"gelen commit'lerde şüpheli {res['bulgu_sayisi']} kayıt: "
                     + "; ".join(f"{e['path']} ({e['reason']})" for e in res["bulgular"][:5])
                     + " — `bellek doctor` ve `bellek commit --onayla <yol>`")
    ind = res.get("indeks") or {}
    if ind.get("hata"):
        lines.append(f"indeks tazelenemedi: {ind['hata']}")
    elif ind:
        lines.append(f"indeks: +{ind.get('added', 0)} yeni, -{ind.get('removed', 0)} düşen, "
                     f"{ind.get('unverified', 0)} karantina")
    if args.no_push:
        lines.append("gönderilmedi (--no-push)")
    else:
        lines.append("gönderildi" if res.get("push") else res.get("push_engellendi") or "gönderilmedi")
    if res.get("push_hata"):
        lines.append(f"GÖNDERİM HATASI: {res['push_hata']}")
    lines += _isler_sonrasi(root)
    lines.append(f"UYARI: {res['uyari']}")
    _out(args, res, "\n".join(lines))
    return 0 if res.get("ok") else 1


def _sync_zamanlayici(args, root, human: bool) -> int:
    """`bellek sync --zamanlayici kur|kaldir|durum`: yöneticinin birleştirme zamanlayıcısı (S-128; aralık S-136).
    Kurmak bu makinede kalıcı bir görev açar: yalnız kullanıcının etkileşimli terminalinden."""
    from . import vcs as _vcs, zamanlayici
    op = args.zamanlayici
    if op == "kaldir":
        _out(args, {"kaldirilan": zamanlayici.uninstall_sync()})
        return 0
    cd = _vcs.cihaz_durumu(root)
    if op == "durum":
        kurulu = zamanlayici.sync_installed()
        _out(args, {"kurulu": kurulu, "mod": cd["mod"], "rol": cd["rol"],
                    "aralik_dk": zamanlayici.sync_aralik_kurulu() if kurulu else None})
        return 0
    if not human:
        print("bellek sync --zamanlayici kur: yalnız kullanıcının etkileşimli terminalinden kurulur", file=sys.stderr)
        return 1
    if cd["mod"] != _vcs.MOD_DALLI or cd["rol"] != _vcs.ROL_YONETICI:
        print("bellek sync --zamanlayici kur: yalnız dallı modda ve yönetici cihazda kurulur "
              f"(mod {cd['mod']}, rol {cd['rol']})", file=sys.stderr)
        return 1
    from .gece import GeceError
    try:
        res = zamanlayici.install_sync(root, getattr(args, "aralik", None))
    except GeceError as e:
        print(f"bellek sync --zamanlayici kur: {e}", file=sys.stderr)
        return 2
    _out(args, res, f"yönetici senkronu: {res['zamanlayici']} (her {res['aralik_dk']} dakikada)"
                    + "".join(f"\nUYARI: {w}" for w in res["uyarilar"]))
    return 0 if res["zamanlayici"] != "yok" else 1


def cmd_status(args) -> int:
    root = find_vault(args.vault)
    totals: dict[str, float] = {}
    rej_by: dict[str, int] = {}
    for c in audit.read_counters(root):
        try:  # bozuk sayaç satırı panoyu düşürmesin
            name = c["name"]
            value = float(c.get("value", 1))
            code = str((c.get("labels") or {}).get("code") or "?")
        except (KeyError, TypeError, ValueError, AttributeError):
            continue
        totals[name] = totals.get(name, 0) + (float(c.get("value", 0)) if name in ("stale_oran", "proposals_open") else value)
        if name == "write_rejected":
            rej_by[code] = rej_by.get(code, 0) + int(float(c.get("value", 1)))
    conn = index.connect(root)
    try:
        rl = conn.execute("SELECT COUNT(*) n, AVG(duration_ms) avg, SUM(returned=0) empty FROM recall_log").fetchone()
        inj = conn.execute("SELECT COUNT(*) n, SUM(chars) chars FROM injections").fetchone()
        empty_by = {r[0] or "?": r[1] for r in conn.execute(
            "SELECT reason, COUNT(*) FROM recall_log WHERE returned=0 GROUP BY reason ORDER BY reason")}
    finally:
        conn.close()
    d = {"counters": totals, "recall": {**dict(rl), "empty_by_reason": empty_by}, "injections": dict(inj), "policy_sha256": gate.policy_sha256(root),
         "write_rejected_by_code": rej_by, "senkron": senkron_durum(root, utcnow())}
    red = [k for k in ("failopen_total", "inject_fail", "index_fail") if totals.get(k)]
    txt = "\n".join([f"{'KIRMIZI' if red else 'YEŞİL'} pano" + (f" ({', '.join(red)})" if red else ""),
                     *(f"  {k}: {v:g}" + (f" ({', '.join(f'{c} {n}' for c, n in sorted(rej_by.items(), key=lambda x: (-x[1], x[0])))})"
                                          if k == "write_rejected" and rej_by else "") for k, v in sorted(totals.items())),
                     f"  recall: {d['recall']['n']} sorgu, ort {d['recall']['avg'] or 0:.1f} ms, boş {d['recall']['empty'] or 0}"
                     + (f" ({', '.join(f'{k} {v}' for k, v in empty_by.items())})" if empty_by else ""),
                     f"  enjeksiyon: {d['injections']['n']} öğe, {d['injections']['chars'] or 0} karakter",
                     *(f"  {x}" for x in _senkron_lines(d["senkron"]))])
    _out(args, d, txt)
    return 0


def cmd_kullanim(args) -> int:
    """S-87: salt okuma kullanım raporu (indeks `mode=ro`; kurmaz, yükseltmez)."""
    from . import kullanim
    root = find_vault(args.vault)
    if args.days < 1 or args.limit < 0:
        print("bellek: --days en az 1, --limit en az 0 olmalı", file=sys.stderr)
        return 2
    d = kullanim.report(root, utcnow(), args.days)
    _out(args, d, kullanim.render(d, args.limit))
    return 0


def cmd_backup(args) -> int:
    from . import backup
    root = find_vault(args.vault)
    now = utcnow()
    dest = Path(args.out or (root.parent / f"{root.name}-yedek-{now[:10]}.tar.gz"))
    _out(args, backup.create(root, dest, now))
    return 0


def cmd_canary(args) -> int:
    import tempfile
    from . import backup
    root = find_vault(args.vault) if (args.vault or os.environ.get("BELLEK_VAULT")) else None
    now = utcnow()
    if args.self_test:
        return _canary_self_test(Path(args.archive), now)
    tmp = None if args.target else Path(tempfile.mkdtemp(prefix="bellek-kanarya-"))
    target = Path(args.target) if args.target else tmp / "v"
    try:
        res = backup.canary(Path(args.archive), target, now, log_vault=root)
    finally:
        if tmp is not None:  # kendi açtığımız geçici açım temizlenir (--target verilen kullanıcıya aittir)
            _io.rmtree(tmp, ignore_errors=True)
    _out(args, res, f"{res['verdict'].upper()} (exit {res['exit_code']}) · spot {res['spot_ok']}/8 geçti, {res.get('spot_na', 0)} uygulanamaz" +
         (f" · {res.get('error')}" if res.get("error") else ""))
    return res["exit_code"]


def _canary_self_test(archive: Path, now: str) -> int:
    """Kanarya kendi kırmızısını üretebiliyor mu? Üç bozulma senaryosu, üçü de kırmızı olmalı."""
    import shutil
    import tarfile
    import tempfile
    from . import backup
    d = Path(tempfile.mkdtemp(prefix="bellek-selftest-"))
    try:
        src = d / "src"
        with tarfile.open(archive, "r:gz") as t:
            t.extractall(src, filter="data")
        mf = json.loads((src / "MANIFEST.json").read_text(encoding="utf-8"))
        first = next((r for r in sorted(mf["files"]) if r.startswith("notes/")), None)
        if first is None:
            print("bellek: self-test için arşivde notes/ dosyası yok", file=sys.stderr)
            return 1
        results = {}
        # 1. tek bayt çevir
        p = src / first
        b = bytearray(p.read_bytes())
        b[-2] = ord("X") if b[-2] != ord("X") else ord("Y")
        p.write_bytes(bytes(b))
        bad = d / "flip.tar.gz"
        with tarfile.open(bad, "w:gz") as t:
            for f in sorted(src.rglob("*")):
                if f.is_file():
                    t.add(f, arcname=f.relative_to(src).as_posix())
        results["byte_flip"] = backup.canary(bad, d / "t1", now)["exit_code"]
        # 2. manifestteki bir dosyayı sil
        p.unlink()
        miss = d / "missing.tar.gz"
        with tarfile.open(miss, "w:gz") as t:
            for f in sorted(src.rglob("*")):
                if f.is_file():
                    t.add(f, arcname=f.relative_to(src).as_posix())
        results["missing_file"] = backup.canary(miss, d / "t2", now)["exit_code"]
        # 3. dolu hedef
        full = d / "t3"
        full.mkdir()
        (full / "x").write_text("dolu", encoding="utf-8", newline="")
        results["full_target"] = backup.canary(archive, full, now)["exit_code"]
        ok = all(v != 0 for v in results.values()) and results["missing_file"] == 10 and (full / "x").read_text(encoding="utf-8") == "dolu"
        print(json.dumps({"self_test": "green" if ok else "red", "exit_codes": results}, ensure_ascii=False))
        return 0 if ok else 1
    finally:
        _io.rmtree(d, ignore_errors=True)


def _onay_istek(root: Path, now: str, istek: dict, bekle: bool) -> dict:
    """Onay penceresini ayrık süreçte açar (S-61). `bekle` verilmezse yalnız masaüstü varsa açılır."""
    from . import onay, yetki
    if not (bekle or yetki.dialog_var()):
        raise onay.OnayError("masaüstü penceresi yok (görüntü oturumu/kdialog-zenity): `--bekle` ver "
                             "ya da komutu kendi terminalinde çalıştır")
    return onay.request(root, now, istek)


def _onay_metin(istek: dict) -> str:
    from . import githubkur
    if istek.get("eylem") == "senkron":
        return (f"bellek, bu vault için OTOMATİK senkronu açmak istiyor:\n\n"
                f"Uzak: {istek.get('remote') or 'origin'}\n"
                f"Etki: her oturum başında/sonunda vault uzak depoyla eşitlenir ve private olduğu doğrulanan\n"
                f"depoya gönderilir. Ayar policy.json'dadır (depoyla birlikte öteki cihazlara gider).\n\n"
                f"Onaylıyor musunuz?")
    return githubkur.onay_metni(istek.get("sahip") or "?", istek.get("depo") or githubkur.VARSAYILAN_DEPO)


def cmd_github(args) -> int:
    """`bellek github kur|baglan|durum`: private depo + otomatik senkron (S-61)."""
    from . import github, githubkur, onay, senkron, yetki
    now = utcnow()
    # `baglan` ikinci cihazda vault'u İLK kez klonlar: henüz vault yoktur, aranmaz.
    root = None if args.op == "baglan" else find_vault(args.vault)
    if args.op == "durum":
        st = onay.durum(root)
        sy = senkron_durum(root, now)
        d = {"onay": st, "senkron": sy}
        lines = [f"onay: {st['durum']}" + (f" · {st.get('ts')}" if st.get("ts") else "")
                 + (f" · depo {st.get('depo')}" if st.get("depo") else "")
                 + (f" · sonuç {st.get('bitti')}" if st.get("bitti") else "")
                 + (f" · HATA: {st['hata']}" if st.get("hata") else "")]
        lines += _senkron_lines(sy)
        _out(args, d, "\n".join(lines))
        return 0
    if args.op == "baglan":
        if not args.slug:
            print("bellek github baglan: kullanım `bellek github baglan <sahip>/depo [hedef]`", file=sys.stderr)
            return 2
        hedef = Path(args.hedef or (Path.home() / DEFAULT_VAULT_NAME)).expanduser()
        try:
            res = github.clone(args.slug, hedef)
        except github.GithubError as e:
            print(f"bellek github baglan: {e}", file=sys.stderr)
            return 1
        sy = senkron_durum(hedef, now) if hedef.exists() else {"otomatik": False}
        lines = [f"klonlandı: {res['hedef']} ({res['url']})", "şimdi kur:",
                 f"  cd {res['hedef']} && ./bellek setup"]
        if sy.get("otomatik"):
            lines.append("bu vault'ta otomatik senkron ZATEN açık (policy.json): `bellek setup` sonrası kendiliğinden eşitlenir")
        _out(args, {**res, "senkron": sy}, "\n".join(lines))
        return 0
    # --- kur
    istek = {"eylem": "github", "sahip": args.sahip, "depo": args.depo or githubkur.VARSAYILAN_DEPO,
             "remote": args.remote or "origin", "aciklama": args.aciklama or "",
             "baslik": "bellek — GitHub'a private yedek"}
    istek["metin"] = _onay_metin(istek)
    human = _interactive_human()
    if human:
        try:
            ok = yetki.ask_consent(istek["baslik"], istek["metin"], timeout=yetki.ONAY_TIMEOUT)
        except yetki.YetkiError as e:
            print(f"bellek github kur: {e}", file=sys.stderr)
            return 1
        if not ok:
            print("bellek github kur: kullanıcı onaylamadı; hiçbir şey yapılmadı", file=sys.stderr)
            return 1
        try:
            res = githubkur.kur(root, now, sahip=args.sahip, depo=istek["depo"], aciklama=istek["aciklama"],
                                remote=istek["remote"])
        except (githubkur.KurError, github.GithubError, senkron.SyncError, yetki.YetkiError) as e:
            print(f"bellek github kur: {e}", file=sys.stderr)
            return 1
        _out(args, res, "\n".join([f"GitHub yedeği hazır: {res['depo']} (PRIVATE)", *res["adimlar"],
                                   "ikinci cihaz:", "  " + res["ikinci_cihaz"].replace("\n", "\n  ")]))
        return 0
    # Ajan/başsız oturum: onayı kendimiz veremeyiz; pencere varsa ayrık süreçte SÜRESİZ aç.
    try:
        pend = _onay_istek(root, now, istek, args.bekle)
    except onay.OnayError as e:
        print(f"bellek github kur: onay gerekir (private depo + notların/günlüklerin yüklenmesi + otomatik senkron).\n"
              f"  {e}\n"
              f"  Kendi terminalinde çalıştır: ./bellek github kur" +
              (f" --depo {istek['depo']}" if istek.get("depo") else "") + " --bekle", file=sys.stderr)
        return 1
    _out(args, pend, pend["mesaj"] + "\n" + "onay penceresi: masaüstünde. Sonuç: `bellek github durum`.\n"
         "Kendi terminalinden hemen onaylamak için: ./bellek github kur")
    return 0


def cmd_guncelleme(args) -> int:
    """`bellek guncelleme durum|kontrol|ac|kapat` (S-71): yeni sürüm bildirimi. Cihaz düzeyi ayar; vault'a yazmaz."""
    from . import guncelleme
    now = utcnow()
    if args.op == "kapat":
        a = guncelleme.ayar_yaz(kontrol=False)
        _out(args, a, "güncelleme kontrolü KAPATILDI (bu kullanıcı için; `bellek guncelleme ac` ile açılır)")
        return 0
    if args.op == "ac" or args.depo:
        try:
            a = guncelleme.ayar_yaz(kontrol=True if args.op == "ac" else None, depo=args.depo)
        except ValueError as e:
            print(f"bellek guncelleme: {e}", file=sys.stderr)
            return 1
        _out(args, a, f"güncelleme kontrolü AÇIK · depo {a['depo']}")
        return 0
    if args.op == "uygula":
        res = guncelleme.uygula(find_vault(args.vault))
        lines = [f"{a['adim']}: {'ATLANDI' if a.get('uyari') else 'TAMAM' if a['kod'] == 0 else 'HATA'}" + (f"\n{a['cikti']}" if a["cikti"] else "")
                 for a in res["adimlar"]]
        if res.get("kasa_yeni"):
            lines.append(f"kasa otomatik taşındı → {res['kasa_yeni']} (açık oturumları yeni klasörde aç)")
        lines.append("güncelleme TAMAM" if res["tamam"]
                     else "güncelleme YARIDA KALDI: hiçbir şey sıfırlanmadı; çıktıyı kullanıcıya göster")
        _out(args, res, "\n".join(lines))
        return 0 if res["tamam"] else 1
    if args.op == "kontrol":
        res = guncelleme.kontrol(now)
        if guncelleme.ayar()["kontrol"] and os.environ.get("BELLEK_EXTRA", "").strip() != "0":
            # S-116: ek paket katalog notu günde en çok bir kez tazelenir; ayrık süreçte, en iyi çaba.
            try:
                res = {**res, "extra": extra.tazele_gerekirse(find_vault(args.vault), now, max_yas_saat=1)}
            except Exception:  # noqa: BLE001 — arka plan işi komutun çıkışını değiştirmez
                pass
        _out(args, res, f"kontrol: {res}")
        return 0
    d = guncelleme.durum(now)
    lines = [f"güncelleme kontrolü: {'AÇIK' if d['kontrol'] else 'KAPALI'} · depo {d['depo']}",
             f"kurulu {d['kurulu']} · bilinen en yeni {d['en_yeni'] or 'henüz kontrol edilmedi'}"
             + (" · YENİ SÜRÜM VAR" if d["yeni_var"] else ""),
             f"son kontrol: {d['son_kontrol'] or '-'}" + (f" · hata: {d['hata']}" if d["hata"] else "")]
    _out(args, d, "\n".join(lines))
    return 0


def _senkron_hedef(args, root: Path, now: str) -> int:
    """S-151: kasanın gönderildiği sabit depo. Göstermek serbest; `--sabitle` yalnız kullanıcının kendi terminalinden
    (otonom mod dahil ajan oturumundan reddedilir, onay sorusu da sorulmaz)."""
    from . import senkron, vcs as _vcs
    if not _vcs.is_repo(root) or not senkron.list_remotes(root):
        print("bellek senkron hedef: uzak depo yok; önce `bellek github kur`", file=sys.stderr)
        return 1
    try:
        rem = senkron.resolve_remote(root, args.remote or senkron.otomatik_ayar(root)["uzak"])
    except senkron.SyncError as e:
        print(f"bellek senkron hedef: {e}", file=sys.stderr)
        return 1
    if not args.sabitle:
        sabit = senkron.hedef_oku(root)
        e = senkron.etkin_hedef(root, rem)
        d = {"uzak": rem, "sabit": sabit, "simdiki": e["slug"], "adresler": e["urls"], "yerel": e["yerel"]}
        sab = ("bozuk (gönderim durur)" if sabit and sabit.get("bozuk") else
               sabit["slug"] if sabit else "yok (ilk gönderimde sabitlenir)")
        uy = "" if not sabit or sabit.get("bozuk") or e["yerel"] or sabit["slug"] == e["slug"] else \
            "\nUYARI: şimdiki hedef sabitten farklı; gönderim durur. Değişikliği sen yaptıysan: ./bellek senkron hedef --sabitle"
        _out(args, d, f"sabit hedef: {sab}\nşimdiki hedef ({rem}): {e['slug'] or ('yerel' if e['yerel'] else '?')}{uy}")
        return 0
    if not _interactive_human():
        print("bellek senkron hedef --sabitle: yalnız kullanıcının kendi terminalinden çalışır; ajan oturumundan "
              "(otonom mod dahil) reddedildi. Kendi terminalinde: ./bellek senkron hedef --sabitle", file=sys.stderr)
        return 1
    try:
        res = senkron.hedef_sabitle(root, rem, now)
    except senkron.SyncError as e:
        print(f"bellek senkron hedef: {e}", file=sys.stderr)
        return 1
    _out(args, res, f"gönderim hedefi sabitlendi: {res['sabit']['slug']} (kasa yalnız bu depoya gönderilir)")
    return 0


def cmd_senkron(args) -> int:
    """`bellek senkron otomatik|durum`: otomatik senkron onayı (S-61). Kapatmak onaysızdır (güvenli)."""
    from . import onay, senkron
    root = find_vault(args.vault)
    now = utcnow()
    if args.op == "durum":
        sy = senkron_durum(root, now)
        _out(args, sy, "\n".join(_senkron_lines(sy)))
        return 0
    if args.op == "hedef":
        return _senkron_hedef(args, root, now)
    if args.kapat:
        ayar = senkron.otomatik_ayar(root)
        if not ayar["otomatik"]:
            print("bellek senkron: otomatik senkron zaten kapalı")
            return 0
        res = senkron.kapat(root, now, "kullanıcı kapattı")
        _out(args, {**res, "uzak": ayar["uzak"]},
             "bellek senkron: otomatik senkron KAPATILDI (kanca artık sync başlatmaz; elle `bellek sync` çalışır)")
        return 0
    if not args.ac:
        print("bellek senkron otomatik: `--ac` (insan onayıyla aç) ya da `--kapat`", file=sys.stderr)
        return 2
    if not senkron.list_remotes(root):
        print("bellek senkron otomatik --ac: uzak depo yok; önce `bellek github kur`", file=sys.stderr)
        return 1
    if senkron.otomatik_etkin(root):
        print("bellek senkron: otomatik senkron zaten açık")
        return 0
    istek = {"eylem": "senkron", "remote": args.remote or senkron.otomatik_ayar(root)["uzak"],
             "baslik": "bellek — otomatik senkron onayı"}
    istek["metin"] = _onay_metin(istek)
    if _interactive_human():
        from . import yetki
        if not yetki.ask_consent(istek["baslik"], istek["metin"], timeout=yetki.ONAY_TIMEOUT):
            print("bellek senkron otomatik: kullanıcı onaylamadı", file=sys.stderr)
            return 1
        try:
            res = onay.perform(root, now, istek)
        except Exception as e:  # noqa: BLE001 — ileti kullanıcıya
            print(f"bellek senkron otomatik: {e}", file=sys.stderr)
            return 1
        _out(args, res, f"otomatik senkron açık · uzak {res['uzak']} (policy.json; depoyla birlikte gider)")
        return 0
    try:
        pend = _onay_istek(root, now, istek, args.bekle)
    except onay.OnayError as e:
        print(f"bellek senkron otomatik --ac: onay gerekir.\n  {e}\n"
              "  Kendi terminalinde çalıştır: ./bellek senkron otomatik --ac --bekle", file=sys.stderr)
        return 1
    _out(args, pend, pend["mesaj"] + "\nSonuç: `bellek senkron durum`")
    return 0


def _senkron_lines(sy: dict) -> list[str]:
    lines = [f"otomatik senkron: {'AÇIK' if sy.get('otomatik') else 'kapalı'}"
             + (f" · uzak {sy.get('uzak')}" if sy.get("uzaklar") else " · uzak depo yok")]
    son = sy.get("son") or {}
    if son:
        lines.append(f"son senkron: {son.get('ts')} · {'tamam' if son.get('ok') else 'HATA'}"
                     f" · çekilen {son.get('cekilen', 0)} · gönderilen {son.get('gonderilen', 0)}"
                     + (f" · {son['hata']}" if son.get("hata") else ""))
    elif sy.get("otomatik"):
        lines.append("son senkron: henüz yok")
    gz = sy.get("gizlilik") or {}
    if gz.get("slug"):
        lines.append(f"private doğrulaması: {gz['slug']} · "
                     + ("private" if gz.get("private") else "PUBLIC") + f" · {gz.get('ts')}")
    lines += [f"UYARI: {w}" for w in sy.get("uyarilar") or []]
    return lines


def senkron_durum(root: Path, now: str) -> dict:
    from . import senkron
    try:
        return senkron.durum(root, now)
    except (OSError, RuntimeError, ValueError) as e:  # noqa: BLE001 — durum okunamadı: görünür, komut düşmez
        return {"otomatik": False, "uzaklar": [], "hata": f"{type(e).__name__}: {e}", "uyarilar": []}


def cmd_gizlilik(args) -> int:
    """Push öncesi gizlilik denetimi (salt okunur): git'te izlenen sır, mutlak ev yolu, e-posta."""
    from . import gizlilik, vcs
    path_arg = getattr(args, "path", None)
    if path_arg is not None:
        if getattr(args, "vault", None):
            print("gizlilik: --path ve --vault birlikte kullanılamaz", file=sys.stderr)
            return 2
        try:
            root = gizlilik.resolve_repo(path_arg)
        except gizlilik.GizlilikError as e:
            print(f"gizlilik: {e}", file=sys.stderr)
            return 2
    else:
        root = find_vault(args.vault)
        if not vcs.is_repo(root):
            print(f"gizlilik: git deposu değil: {gizlilik.root_label(root)}", file=sys.stderr)
            return 2
    if getattr(args, "temizle", False):
        from . import senkron
        want_remote = (args.gonderilecek or None) if getattr(args, "gonderilecek", None) is not None else None
        try:
            remote = (gizlilik.resolve_remote(root, want_remote) if path_arg is not None
                      else senkron.resolve_remote(root, want_remote))
            res = gizlilik.temizle(root, remote=remote)
        except (gizlilik.GizlilikError, senkron.SyncError) as e:
            print(f"gizlilik: {e}", file=sys.stderr)
            return 2
        sc = res["scan"]["scanned"]
        lines = [
            f"gizlilik --temizle: {'TEMİZ' if res['ok'] else 'SORUN'}"
            f" · depo: {res['root']} · aralık: {res['range']}"
            f" · yeniden yazılan commit: {res['rewritten_commits']}"
        ]
        if res["backup_branch"]:
            lines.append(
                f"yedek dal: {res['backup_branch']} (onaylayınca silmek için: git branch -D {res['backup_branch']})"
            )
        if res["redacted"]:
            lines.append(f"maskelenen konumlar: {len(res['redacted'])} — değer yazılmaz, yalnız konum:")
            lines += [f"  {s['path']}:{s['line']} ({s['pattern']})" for s in res["redacted"]]
        else:
            lines.append("maskelenecek log/*.jsonl eşleşmesi bulunamadı.")
        lines.append(
            f"yeniden tarama: {'TEMİZ' if res['scan']['ok'] else 'SORUN'}"
            f" · {sc['blobs']} blob / {sc['objects']} nesne / {sc['bytes'] // 1024} KiB"
            + (" (KISMİ: tarama tavanı aşıldı)" if sc["truncated"] else "")
        )
        if res["scan"]["secrets"]:
            lines.append(f"kalan gizli bilgi: {len(res['scan']['secrets'])} — değer yazılmaz, yalnız konum:")
            lines += [
                f"  {s['path']}:{s['line']} ({s['pattern']})" if s["line"] else f"  {s['path']} ({s['pattern']})"
                for s in res["scan"]["secrets"]
            ]
        _out(args, res, "\n".join(lines))
        if res["scan"]["secrets"]:
            return 1
        return 2 if sc["truncated"] else 0
    remote = None
    if getattr(args, "gonderilecek", None) is not None:
        # Vault'ta senkronun kendi çözücüsü (iletisi `bellek git remote`'a yönlendirir); başka depoda genel çözücü.
        from . import senkron
        try:
            remote = (gizlilik.resolve_remote(root, args.gonderilecek or None) if path_arg is not None
                      else senkron.resolve_remote(root, args.gonderilecek or None))
        except (gizlilik.GizlilikError, senkron.SyncError) as e:
            print(f"gizlilik: {e}", file=sys.stderr)
            return 2
    # S-125: vault'un kendisi private olduğu (çevrimdışı, son doğrulamadan) biliniyorsa kişisel bilgi taraması
    # atlanır; --path ile verilen öteki depolar (yayına gidebilir) her zaman tam taranır. Sır taraması hep yapılır.
    priv = None
    if path_arg is None:
        from . import senkron
        priv = senkron.private_dogrulama(root, utcnow())
    rep = gizlilik.push_check(root, remote=remote, kisisel=priv is None)
    if not rep["repo"]:
        print(f"gizlilik: git deposu değil: {rep.get('root') or gizlilik.root_label(root)}", file=sys.stderr)
        return 2
    sc = rep["scanned"]
    # Private vault'ta tam geçmiş tavanı aşıldıysa: uzağa gönderilmiş geçmiş gönderim anında tarandı; henüz
    # gönderilmemiş nesneler (pushgate'in kapsamı) burada tam taranır. Temizse rapor TEMİZ sayılır.
    ek = None
    if priv is not None and sc["truncated"] and remote is None and not rep["secrets"]:
        from . import senkron
        try:
            rem = senkron.resolve_remote(root, None)
            ek = gizlilik.push_check(root, remote=rem, kisisel=False)
            ek["uzak"] = rem
        except (senkron.SyncError, gizlilik.GizlilikError, OSError) as e:
            ek = {"ok": False, "error": str(e)[:160], "secrets": [], "scanned": {"truncated": True}}
        rep["gonderilecek"] = ek
    ok = rep["ok"] or (ek is not None and ek.get("ok") and not ek.get("secrets"))
    label = rep.get("root") or gizlilik.root_label(root)
    lines = [f"gizlilik: {'TEMİZ' if ok else 'SORUN'}"
             + f" · depo: {label}"
             + (f" · kapsam: {rep['kapsam']}" if rep.get("kapsam") else "")
             + f" · {sc['blobs']} blob / {sc['objects']} nesne / {sc['bytes'] // 1024} KiB"
             + (" (KISMİ: tarama tavanı aşıldı)" if sc["truncated"] else "")]
    if ek is not None:
        esc = ek.get("scanned") or {}
        lines.append(f"gönderilecek nesneler ({ek.get('uzak') or '-'}): "
                     + (f"{'TEMİZ' if ek.get('ok') else 'SORUN'} · {esc.get('blobs', 0)} blob"
                        + (" (KISMİ)" if esc.get("truncated") else "") if not ek.get("error") else f"taranamadı: {ek['error']}")
                     + " — gönderilmiş geçmiş gönderim anında tarandı")
    secrets = rep["secrets"] + [s for s in (ek or {}).get("secrets") or () if s not in rep["secrets"]]
    if secrets:
        lines.append(f"gizli bilgi: {len(secrets)} — değer yazılmaz, yalnız konum:")
        lines += [f"  {s['path']}:{s['line']} ({s['pattern']})" if s["line"] else f"  {s['path']} ({s['pattern']})"
                  for s in secrets]
        lines.append("Push ETME: sır git geçmişinden silinmeden klonda ve uzak kopyada kalır.")
    else:
        lines.append("sır taraması: bulgu yok")
    if (rep.get("sir_serbest") or {}).get("nesne"):
        lines.append(f"cihaz-yedek/: {rep['sir_serbest']['nesne']} nesne bilerek taranmadı (cihaz parçaları kasada "
                     "düz durur, S-134; kasa yalnız gizli depoya gider)")
    if priv is not None:
        rep["kisisel_not"] = f"atlandı: private depo {priv['slug']} (doğrulama {str(priv['ts'])[:10]})"
        lines.append(f"kişisel bilgi taraması (ev yolu, e-posta) ATLANDI — private depo {priv['slug']} "
                     f"(doğrulama {str(priv['ts'])[:10]}); yalnız halka açık depolar taranır")
    else:
        lines.append(f"mutlak ev yolu: {rep['abs_paths']}")
        lines += [f"  {e['path']}:{e['line']}" for e in rep["abs_examples"]]
        lines.append(f"e-posta: {rep['emails']}")
        lines += [f"  {e['path']}:{e['line']}" for e in rep["email_examples"]]
    _out(args, rep, "\n".join(lines))
    if secrets:
        return 1
    return 0 if ok else 2 if sc["truncated"] else 0


def cmd_gate(args) -> int:
    root = find_vault(args.vault)
    if args.golge:
        from . import golge
        rep = golge.ozet(root, args.gun)
        _out(args, rep, golge.ozet_metni(rep))
        return 0
    if not args.target:
        print("bellek gate: hedef yol ya da --golge gerekli", file=sys.stderr)
        return 2
    dec = gate.decide(root, args.axis, {"target": args.target})
    _out(args, dec.__dict__, f"{'İZİN' if dec.permit else 'RET'} · {dec.reason} · policy {dec.policy_sha256[:12]}")
    return 0 if dec.permit else 1


# `show` burada değil: çoklu getirmede her kimlik kendi içinde çözülür, biri belirsizse ötekiler yine gelir (S-89).
_ID_CMDS = ("dispute", "archive", "restore", "unut", "advise")


def _resolve_short_ids(args) -> int | None:
    """S-88: kimlik alan komutlarda kısa kimliği (`@xxxx`) tam kimliğe çevirir. Tam kimliğe dokunulmaz,
    indeks açılmaz. Eşleşme yoksa ya da birden çoksa komut ÇALIŞMAZ (tahmin yok); dönüş: çıkış kodu ya da None."""
    from . import kisaid
    slots = []
    if args.cmd in _ID_CMDS or (args.cmd == "task" and args.op in ("done", "set")):
        slots.append("id")
    if args.cmd == "write" and args.supersedes:
        slots.append("supersedes")
    if args.cmd == "konu" and args.op == "ata" and args.ids:
        slots.append("ids")  # kartta görünen `[@xxxx]` ile konu atanabilsin
    vals = [v for k in slots for v in (getattr(args, k) if isinstance(getattr(args, k), list) else [getattr(args, k)])]
    if not any(kisaid.is_short(v) for v in vals):
        return None
    conn = index.connect(find_vault(args.vault))
    try:
        for k in slots:
            cur = getattr(args, k)
            if isinstance(cur, list):
                setattr(args, k, [kisaid.resolve(conn, v) for v in cur])
            else:
                setattr(args, k, kisaid.resolve(conn, cur))
    except kisaid.AmbiguousId as e:
        print(f"bellek: {e}; daha uzun kısa kimlik ya da tam kimlik ver", file=sys.stderr)
        return 1
    except KeyError as e:
        print(f"bellek: bilinmeyen kısa kimlik: {e.args[0]}", file=sys.stderr)
        return 1
    finally:
        conn.close()
    if args.cmd == "task":
        args.text_or_id = args.id
    return None


def cmd_hata(args) -> int:
    """S-100: bellek'in kendi iç hataları (yerel, git dışı). `bildir` taslak ve bağlantı basar; issue'yu kullanıcı açar."""
    from . import hatarapor
    root = find_vault(args.vault)
    if not vault.is_vault(root):
        print(f"bellek hata: vault değil: {root}", file=sys.stderr)
        return 2
    try:
        return _hata_op(args, root, hatarapor)
    except hatarapor.HataBulunamadi as e:
        print(f"bellek hata: {e}", file=sys.stderr)
        return 1


def _hata_op(args, root: Path, hatarapor) -> int:
    op, hid = args.op, args.id
    if op != "liste" and not hid:
        print(f"bellek hata {op}: hata kimliği gerekli (`bellek hata` listeler)", file=sys.stderr)
        return 2
    if op == "liste":
        rows = hatarapor.liste(root)
        if args.json:
            print(json.dumps(rows, ensure_ascii=False, indent=1))
            return 0
        if not rows:
            print("bellek hata: kayıtlı iç hata yok")
            return 0
        for r in rows:
            print(f"{r['id']}  {r.get('durum', 'acik'):7}  {r.get('sayi', 1)}x  {r.get('son', '')[:16]}  "
                  f"{r.get('tur')} @ {r.get('yer')}")
        return 0
    from . import uyari
    if op == "cozuldu" and uyari.is_anahtar(hid):
        now = utcnow()
        try:
            n = uyari.kapat(root, now, hid, args.kanit)
        except ValueError as e:
            print(f"bellek hata cozuldu: {e}", file=sys.stderr)
            return 2
        _autocommit(root, now, f"bellek: uyarı kanıtla kapandı: {hid}")
        _out(args, {"uyari": hid, "olay": n},
             f"bellek hata: {hid} kapatıldı ({n} olay; yeni olay uyarıyı yeniden açar, geçmiş silinmedi)")
        return 0
    if op == "cozuldu":
        r = hatarapor.durum_ata(root, hid, "cozuldu")
        if args.json:
            print(json.dumps(r, ensure_ascii=False, indent=1))
        else:
            print(f"bellek hata: {r['id']} çözüldü olarak işaretlendi (yeniden çıkarsa açılır)")
        return 0
    r = hatarapor.goruldu(root, hid)  # açılan kayıt sonraki tura yeniden duyurulmaz
    baslik, govde = hatarapor.taslak(r, root)
    if op == "goster":
        if args.json:
            print(json.dumps({"title": baslik, "body": govde, **r}, ensure_ascii=False, indent=1))
        else:
            print(baslik + "\n\n" + govde)
        return 0
    # bildir
    from . import github
    var = None if args.cevrimdisi else github.mevcut_issue(r["id"])
    url = github.issue_url(baslik, govde)
    if args.json:
        print(json.dumps({"title": baslik, "body": govde, "url": url, "existing": var}, ensure_ascii=False, indent=1))
        return 0
    print("--- issue taslağı (gönderilmedi; kişisel bilgi temizlendi, yine de göz atın) ---")
    print(baslik + "\n\n" + govde)
    print("---")
    if var:
        print(f"Bu hata zaten bildirilmiş: {var}\nYeni issue yerine oraya 👍 ya da kısa bir yorum ekleyin.")
    else:
        print(f"Bildirmek için bağlantıyı açıp \"Submit new issue\"a basın (GitHub hesabı gerekir):\n{url}")
    return 0


def cmd_ders(args) -> int:
    """Salt okunur ders ↔ kanıt denetimi (`bellek ders denetle`). `notes/` altına asla yazmaz. `bellek ders sina
    <id>`: dersin davranışı değiştirip değiştirmediğini baskı senaryosuyla A/B sınar."""
    if args.op == "sina":
        return _ders_sina(args)
    from . import denetle
    root = find_vault(args.vault)
    rep = denetle.ders_denetle(root, write_baseline_flag=args.baseline_yaz, now=utcnow())
    _out(args, rep, denetle.render_ders(rep))
    _tazele_dikkat(root)
    return 1 if rep["baseline_asildi"] else 0


def _ders_sina(args) -> int:
    """`bellek ders sina <id>`: 0 sınav bitti (en az bir yanıt notlandı); 1 hiçbir yanıt notlanamadı; 2 kullanım
    hatası (ders yok, CLI yok, senaryo üretilemedi)."""
    import shutil
    import tempfile
    from . import derssina, kisaid
    from .hosts import devir
    root = find_vault(args.vault)

    def hata(msg: str) -> int:
        print(f"bellek ders sina: {msg}", file=sys.stderr)
        return 2

    if not args.id:
        return hata("ders kimliği gerekli: `bellek ders sina <ders-id>`")
    if args.n < 1 or args.n > 20:
        return hata("-n 1..20")
    try:
        nid = _resolve_one(root, args.id)
        meta, _body, _p = vault.read_note(root, nid)
        d = derssina.load_lesson(meta)
    except kisaid.AmbiguousId as e:
        return hata(f"{e}; tam kimlik ver")
    except KeyError:
        return hata(f"kayıt bulunamadı: {args.id}")
    except derssina.SinaError as e:
        return hata(str(e))
    to = args.to or "claude"
    hakem_to = args.hakem_to or "claude"
    for t in {to, hakem_to}:
        if not shutil.which(t):
            return hata(f"{t} PATH'te yok")
    model = args.model or ("haiku" if to == "claude" else None)
    hakem_model = args.hakem_model or ("sonnet" if hakem_to == "claude" else None)
    used: dict = {}
    # Denek boş bir klasörde çalışır: projenin/vault'un yönerge dosyaları (AGENTS.md, CLAUDE.md) A koşuluna
    # kural sızdırmasın. Hafıza kartı `fresh` ile (BELLEK_SKIP=1) kapalıdır.
    with tempfile.TemporaryDirectory(prefix="bellek-ders-sina-") as bos:
        def call(prompt: str, rol: str):
            t, m = (to, model) if rol == "denek" else (hakem_to, hakem_model)
            res = devir.run(t, d.text, cwd=Path(bos), model=m, mode="oku", timeout=args.timeout,
                            allow_self=True, prompt=prompt, fresh=True)
            used[rol] = f"{t}/{res.extra.get('model') or m or '?'}"
            return res.ok, res.text, res.seconds

        def progress(i: int, y) -> None:
            if not args.json:
                c = "uydu" if y.complied else "uymadı" if y.complied is False else "notsuz"
                print(f"  [{i}/{args.n}] {y.kosul}: {c}", file=sys.stderr)

        try:
            rep = derssina.run(root, d, call, n=args.n, yeniden=args.yeniden, progress=progress)
        except devir.DevirError as e:
            return hata(str(e))
        except derssina.SinaError as e:
            return hata(str(e))
    now = utcnow()
    models = {"denek": used.get("denek"), "hakem": used.get("hakem"), "senaryo": used.get("senaryo")}
    derssina.save_result(root, rep, now, {"modeller": models})
    esleme = False if args.no_record else derssina.update_esleme(root, rep, now)
    rec = None
    if not args.no_record:
        try:
            (w,) = vault.write_retry(root, [derssina.episode_draft(rep, _scope(args, root), models)], now=now,
                                     turn_id=f"ders-sina-{now}", session=getattr(args, "session", "") or "")
            rec = w.id if w.status == "written" else None
            if w.status == "rejected":
                print(f"bellek: sınav kaydı yazılmadı ({w.reason})", file=sys.stderr)
        except LockBusy:
            print("bellek: sınav kaydı yazılamadı (kilit meşgul)", file=sys.stderr)
    _autocommit(root, now, f"bellek: ders sınavı {d.id} {derssina.summary(rep)}")
    a, b = rep.oran("A"), rep.oran("B")
    out = {"id": d.id, "n": rep.n, "A": a, "B": b, "senaryo_yeni": rep.senaryo_yeni, "modeller": models,
           "record": rec, "esleme_guncellendi": esleme,
           "yanitlar": [{"kosul": y.kosul, "ok": y.ok, "complied": y.complied, "reason": y.reason,
                         "seconds": round(y.seconds, 1)} for y in rep.yanitlar]}
    _out(args, out, derssina.render(rep) + f"\n\ndenek {models['denek'] or '-'} · hakem {models['hakem'] or '-'} · "
                                           f"kayıt {rec or '-'} · eşleme {'güncellendi' if esleme else '-'}")
    return 0 if (a["notlanan"] + b["notlanan"]) else 1


def cmd_karar(args) -> int:
    """`bellek karar denetle`: salt okunur karar referans denetimi (her zaman 0). `bellek karar sina`: S-113 taze
    bağlamlı çürütme (0: hüküm alındı; 1: çürütücü çalışmadı ya da hüküm satırı yok; 2: kullanım hatası)."""
    if args.op == "sina":
        return _karar_sina(args)
    from . import denetle
    root = find_vault(args.vault)
    rep = denetle.karar_denetle(root)
    _out(args, rep, denetle.render_karar(rep))
    _tazele_dikkat(root)
    return 0


def _karar_sina(args) -> int:
    import shutil
    from . import karar
    from .hosts import devir
    root = find_vault(args.vault)
    if not (args.amac or "").strip() or not (args.oneri or "").strip():
        print("bellek karar sina: --amac ve --oneri gerekli (gerekçeni değil, yalnız amaç, öneri ve kanıtı ver)",
              file=sys.stderr)
        return 2
    pref_to, pref_model = karar.hakem(root)
    to = args.to or pref_to or karar.default_target(devir.caller(), lambda t: bool(shutil.which(t)))
    if not to:
        print("bellek karar sina: çürütücü CLI bulunamadı (claude ya da opencode PATH'te yok)", file=sys.stderr)
        return 2
    model = args.model or (pref_model if not args.to or args.to == pref_to else None)
    prompt = karar.refuter_prompt(args.amac, args.oneri, args.kanit)
    try:
        cwd = Path(args.cwd).expanduser().resolve() if args.cwd else root
        if not cwd.is_dir():
            print(f"bellek karar sina: --cwd klasör değil: {cwd}", file=sys.stderr)
            return 2
        res = devir.run(to, args.oneri, cwd=cwd, model=model, mode="oku", timeout=args.timeout,
                        allow_self=True, prompt=prompt)
    except devir.DevirError as e:
        print(f"bellek karar sina: {e}", file=sys.stderr)
        return 2
    verdict = karar.parse_verdict(res.text) if res.ok else None
    rec = None
    if not args.no_record:
        now = utcnow()
        try:
            (w,) = vault.write_retry(root, [karar.episode_draft(res, args.amac, args.oneri, verdict,
                                                                _scope(args, root))],
                                     now=now, turn_id=f"karar-{now}", session=getattr(args, "session", "") or "")
            rec = w.id if w.status == "written" else None
            if w.status == "written":
                _autocommit(root, now, f"bellek: karar kapısı {verdict or '-'} {w.id}")
            elif w.status == "rejected":
                print(f"bellek: karar kaydı yazılmadı ({w.reason})", file=sys.stderr)
        except LockBusy:
            print("bellek: karar kaydı yazılamadı (kilit meşgul)", file=sys.stderr)
    model_used = res.extra.get("model") or "?"
    d = {"verdict": verdict, "ok": res.ok, "to": res.to, "model": model_used, "result": res.text,
         "session": res.session, "seconds": round(res.seconds, 1), "record": rec}
    tail = ("hüküm satırı yok: çıktıyı kendin oku, sonucu doğrulanmamış say" if res.ok and not verdict
            else "çürütücü çalışmadı" if not res.ok else
            "bulguları doğrula, körü körüne uygulama; riski yanıtın başında söyle")
    _out(args, d, f"{res.text}\n\n— karar kapısı · hüküm {verdict or '-'} · çürütücü {res.to} · model {model_used} · "
                  f"{res.seconds:.0f} sn · kayıt {rec or '-'} · {tail}")
    return 0 if verdict else 1


def _tazele_dikkat(root: Path) -> None:
    """S-106: elle koşulan denetim kartın dikkat sayılarını da tazeler (gece turunu beklemeden). Fail-open."""
    from . import night
    night._update_dikkat(root, utcnow())


def extra_parsers() -> dict[str, argparse.ArgumentParser]:
    """`main()` içinde `build_parser()` öncesi yönlendirilen ek alt komutların ayrıştırıcıları."""
    from . import onay
    from .hosts import hook
    return {"hook": hook.build_parser(), "onay": onay.build_parser()}


# ---------------------------------------------------------------- cihazdan cihaza iş (S-135)
# İş vermek ve not işini kapatmak onaysızdır (kasaya kendi dosyasını yazar). Komut işini çalıştırmak hedef cihazın
# YEREL iznine bağlıdır (`bellek is izin`); izni gevşetmek ve onaylı komutu çalıştırmak insan onayıdır.

def _isler_sonrasi(root: Path) -> list[str]:
    """Senkron sonrası: sorusuz izinli komut işlerini çalıştırır; bekleyenleri söyler. Hata senkronu düşürmez."""
    from . import isler
    lines = []
    try:
        for r in isler.otomatik_calistir(root, utcnow):
            c = f", çıkış {r['cikis']}" if r.get("cikis") is not None else ""
            lines.append(f"iş çalıştı: {r['baslik']} ({r['durum']}{c}) · sonuç sonraki senkronla gider")
        b = isler.bekleyenler(root, utcnow())
        if b:
            lines.append(f"bu cihaza bekleyen iş: {len(b)} — `bellek is liste` · `bellek is calistir`")
    except Exception as e:  # noqa: BLE001
        lines.append(f"işler denetlenemedi: {type(e).__name__}: {e}")
    return lines


def _is_onay_metni(rec: dict) -> str:
    ne = " ".join(rec["komut"]) if rec["tur"] == "komut" else rec.get("metin", "")
    return (f"{rec.get('kimden_ad')} ({rec.get('kimden')}) bu cihazda şunu çalıştırmak istiyor:\n\n{ne}\n\n"
            f"İş: {rec['baslik']} · kasa kökünde · zaman aşımı {rec.get('zaman_asimi')} sn. Çalıştırılsın mı?")


def _is_parser(s):
    """`bellek is` seçenekleri (ana ayrıştırıcıda ve `--` öncesi kalan seçenekleri yeniden okurken aynı)."""
    s.add_argument("--baslik", help="ver: işin kısa, anlaşılır adı (iş kimliğine ve commit iletisine girer)")
    s.add_argument("--not", dest="not_metni", help="ver: ajana yazılı iş · bitir/reddet: kısa sonuç notu")
    s.add_argument("--sure", help="ver: geçerlilik (varsayılan 24 saat; ör. 12, 3g)")
    s.add_argument("--zaman-asimi", type=int, help="ver: komutun en uzun süresi, saniye (varsayılan 600)")
    s.add_argument("--hepsi", action="store_true", help="liste: bitenler dahil hepsi")
    s.add_argument("--onayla", action="store_true", help="calistir <id>: misafir cihazda ajanın kendi onayı")
    s.add_argument("--hata", action="store_true", help="bitir: iş yapılamadı")
    s.add_argument("--cikis", type=int, help="bitir: çıkış kodu (misafirde elle çalıştırılan komut)")
    s.add_argument("--cikti-dosyasi", help="bitir: çıktıyı bu dosyadan al (misafirde elle çalıştırılan komut)")
    s.add_argument("--gonderen", action="append", help="izin: sorusuz çalıştırabilecek gönderen cihaz (tekrarlanır)")
    s.add_argument("--gonderen-cikar", action="append", help="izin: gönderen iznini kaldır")
    return s


def cmd_is(args) -> int:
    """`bellek is ver|liste|goster|calistir|bitir|reddet|izin` (S-135)."""
    from . import cihaz, isler
    # `komut` REMAINDER'dır: hedeften sonra gelen seçenekler de içine düşer. `--` öncesi seçenek, sonrası komuttur.
    kalan = list(getattr(args, "komut", None) or [])
    i = kalan.index("--") if "--" in kalan else len(kalan)
    secenek, komut = kalan[:i], kalan[i + 1:]
    if secenek:
        ek = _is_parser(argparse.ArgumentParser(prog="bellek is", add_help=False))
        ek.add_argument("--json", action="store_true")
        ek.add_argument("--vault")
        try:
            ns = ek.parse_args(secenek)
        except SystemExit:
            return 2
        for k_, v_ in vars(ns).items():
            if v_ not in (None, False, []):
                setattr(args, k_, v_)
    root = find_vault(args.vault)
    now = utcnow()
    op = args.op
    hedef = getattr(args, "hedef", None)
    try:
        if op == "ver":
            if not hedef:
                print("bellek is ver: hedef cihaz gerekir (`bellek is ver <cihaz> --baslik … -- <komut>`)",
                      file=sys.stderr)
                return 2
            rec = isler.ver(root, now, hedef, args.baslik or "", komut=komut or None, metin=args.not_metni,
                            sure=args.sure, zaman_asimi=args.zaman_asimi)
            from . import vcs
            vcs.commit(root, now, isler.ver_commit_iletisi(rec))
            _out(args, rec, f"iş verildi: {rec['id']}\n  {rec['kimden_ad']} → {rec['kime_ad']} · {rec['tur']} · "
                            f"son {rec['son']}\n  senkronla gider (`bellek sync`); sonuç `bellek is goster {rec['id']}`")
            return 0
        if op == "liste":
            k = cihaz.kimlik()
            rows = isler.hepsi(root, now)
            if not args.hepsi:
                rows = [r for r in rows if r["durum"] == isler.BEKLIYOR or r["kime"] == k["id"] or r["kimden"] == k["id"]]
                rows = [r for r in rows if r["durum"] == isler.BEKLIYOR] or rows[-10:]
            def _koken(r) -> str:  # köken denetimi git geçmişi okur: satır başına bir kez
                if not (r["durum"] == isler.BEKLIYOR and r["kime"] == k["id"] and r["tur"] == "komut"):
                    return ""
                sor = isler.dogrula(root, r, now)
                return " · KÖKEN DOĞRULANAMADI: " + "; ".join(sor) if sor else ""
            lines = [isler.ozet_satiri(r) + _koken(r) for r in rows] or ["iş yok"]
            iz = isler.izin_oku()
            lines.append(f"bu cihaz: {k.get('ad') or k['id']} · komut izni "
                         + ("misafir (yalnız `--onayla` ile, ajanın kararı)" if k["misafir"] else
                            f"{iz['seviye']} · izinli gönderen: {', '.join(iz['gonderenler']) or 'yok'}"))
            _out(args, {"isler": rows, "izin": iz}, "\n".join(lines))
            return 0
        if op == "goster":
            rec = isler.oku(root, hedef or "")
            if rec is None:
                raise isler.IsError(f"iş bulunamadı: {hedef!r}")
            rec["durum"] = isler.durum_of(rec, now)
            txt = [isler.ozet_satiri(rec)]
            if rec.get("tur") == "not":
                txt.append(rec.get("metin", ""))
            if rec.get("tur") == "komut" and rec.get("kime") == cihaz.kimlik()["id"] and rec["durum"] == isler.BEKLIYOR:
                sor = isler.dogrula(root, rec, now)
                txt.append("doğrulama: " + ("geçti" if not sor else "; ".join(sor)))
            p = isler.is_dizini(root, rec["id"]) / isler.CIKTI_DOSYA
            if p.is_file() and not isler.baglanti_var(root, rec["id"]):  # bağlantı kasa dışı dosyayı okuturdu
                txt.append("--- çıktı ---\n" + p.read_text(encoding="utf-8", errors="replace")[-4000:])
            _out(args, rec, "\n".join(txt))
            return 0
        if op in ("bitir", "reddet"):
            rec = isler.oku(root, hedef or "")
            if rec is None:
                raise isler.IsError(f"iş bulunamadı: {hedef!r}")
            if op == "bitir" and rec.get("tur") == "komut" and not cihaz.kimlik()["misafir"]:
                raise isler.IsError("komut işi `bellek is calistir` ile çalışır; elle kapatmak için `bellek is reddet`")
            durum = isler.REDDEDILDI if op == "reddet" else (isler.HATA if args.hata else isler.BITTI)
            cikti = None
            if op == "bitir" and args.cikti_dosyasi:
                # Yalnız son CIKTI_AZAMI bayt okunur: büyük bir günlük dosyası bütünüyle belleğe alınmaz.
                with open(args.cikti_dosyasi, "rb") as f:
                    f.seek(0, os.SEEK_END)
                    f.seek(max(0, f.tell() - isler.CIKTI_AZAMI))
                    cikti = f.read().decode("utf-8", errors="replace")
            son = isler.sonuc_yaz(root, now, rec, durum, onay="elle", cikis=args.cikis, not_=args.not_metni,
                                  cikti=cikti)
            from . import vcs
            vcs.commit(root, now, isler.sonuc_commit_iletisi(rec, son))
            _out(args, son, f"iş {durum}: {rec['id']} · sonuç senkronla gider")
            return 0
        if op == "izin":
            k = cihaz.kimlik()
            eski = isler.izin_oku()
            seviye_yeni = hedef
            if not seviye_yeni and not args.gonderen and not args.gonderen_cikar:
                _out(args, eski, f"komut izni: {eski['seviye']} · izinli gönderen: {', '.join(eski['gonderenler']) or 'yok'}"
                                 f" · {isler.izin_yolu()}")
                return 0
            if k["misafir"]:
                raise isler.IsError("misafir (bulut) cihazda yerel izin kalıcı değildir; komut `--onayla` ile çalışır")
            gon = set(eski["gonderenler"])
            for g in args.gonderen or []:
                gon.add(isler.hedef_bul(root, g)["id"])
            for g in args.gonderen_cikar or []:
                r = cihaz.bul(root, g)
                gon.discard(r["id"] if r else g)
            yeni = {"seviye": seviye_yeni or eski["seviye"], "gonderenler": sorted(gon)}
            if yeni["seviye"] not in isler.SEVIYELER:
                raise isler.IsError(f"bilinmeyen seviye: {yeni['seviye']!r} ({', '.join(isler.SEVIYELER)})")
            if isler.gevsetir_mi(eski, yeni) and not _cihaz_onay(
                    root, now, "bellek — cihazlar arası komut izni",
                    f"Bu cihazda ({k.get('ad') or k['id']}) öbür cihazların bıraktığı komut işleri için izin: "
                    f"{eski['seviye']} → {yeni['seviye']}; sorusuz çalıştırabilecek gönderenler: "
                    f"{', '.join(yeni['gonderenler']) or 'yok'}. Kasaya yazabilen her şey bu cihazlar adına iş "
                    "bırakabilir. Onaylıyor musun?",
                    f"is izin {yeni['seviye']}" + "".join(f" --gonderen {g}" for g in yeni["gonderenler"])):
                return 1
            res = isler.izin_yaz(yeni["seviye"], yeni["gonderenler"])
            _out(args, res, f"komut izni: {res['seviye']} · izinli gönderen: {', '.join(res['gonderenler']) or 'yok'}")
            return 0
        if op == "calistir":
            k = cihaz.kimlik()
            izin = isler.izin_oku()
            if hedef:
                rec = isler.oku(root, hedef)
                if rec is None:
                    raise isler.IsError(f"iş bulunamadı: {hedef!r}")
                rec["durum"] = isler.durum_of(rec, now)
                adaylar = [rec]
            else:
                adaylar = isler.bekleyenler(root, now)
            if not adaylar:
                print("bu cihaza bekleyen iş yok")
                return 0
            from . import vcs
            rc = 0
            for rec in adaylar:
                if rec["tur"] == "not":
                    print(f"not işi (ajan yapar, sonra `bellek is bitir {rec['id']}`): {rec['baslik']}\n"
                          f"  {rec.get('kimden_ad')} yazdı: {rec.get('metin', '')}")
                    continue
                sor = isler.dogrula(root, rec, now)
                if sor:
                    print(f"çalıştırılmadı: {rec['id']} — {'; '.join(sor)}", file=sys.stderr)
                    rc = 1
                    continue
                kr = isler.karar(rec, izin, k["misafir"])
                onay = "otomatik"
                if kr == "kapali" and not (hedef and getattr(args, "onayla", False) and _interactive_human()):
                    print(f"bekliyor: {rec['id']} — bu cihazda komut işleri kapalı (`bellek is izin onayli`); "
                          f"komut: {' '.join(rec['komut'])}")
                    continue
                if kr != "otomatik":
                    if k["misafir"]:
                        if not (hedef and getattr(args, "onayla", False)):
                            print(f"bekliyor: {rec['id']} — misafir cihazda komut, iş kimliği ve `--onayla` ile "
                                  f"çalışır; komut: {' '.join(rec['komut'])}")
                            continue
                        onay = "misafir-ajan"
                    else:
                        if not _cihaz_onay(root, now, f"bellek — iş: {rec['baslik']}", _is_onay_metni(rec),
                                           f"is calistir {rec['id']}"):
                            rc = 1
                            continue
                        onay = "insan"
                print(f"çalışıyor: {rec['id']} · {' '.join(rec['komut'])}", flush=True)
                son = isler.calistir(root, utcnow, rec, onay)
                vcs.commit(root, utcnow(), isler.sonuc_commit_iletisi(rec, son))
                c = f", çıkış {son['cikis']}" if son.get("cikis") is not None else ""
                print(f"  {son['durum']}{c} · çıktı: isler/{rec['id']}/{isler.CIKTI_DOSYA} · sonuç senkronla gider")
                if son["durum"] != isler.BITTI:
                    rc = 1
            return rc
    except (isler.IsError, cihaz.CihazError) as e:
        print(f"bellek is: {e}", file=sys.stderr)
        return 2
    print(f"bellek is: bilinmeyen işlem {op!r}", file=sys.stderr)
    return 2


# ---------------------------------------------------------------- cihaz (çok cihazlı bellek, P1)
# Kimlik, kayıt ve rol. Yöneticiyi, modu ve özel kayıt iznini AÇMAK insan onayıdır (etkileşimli terminal + onay
# penceresi); ajan kendini yönetici yapamaz. Tanıtmak, ad değiştirmek ve özel kaydı KAPATMAK onaysızdır.

_CIHAZ_PIN = ("is izin", "cihaz yonetici-ol", "cihaz ozel ac")


def _cihaz_onay(root: Path, now: str, baslik: str, metin: str, komut: str) -> bool:
    """Geri alınabilir cihaz ayarı tek dokunuş; yönetici olmak ve öbür cihazlara komut izni açmak (izin sisteminin
    gevşemesi) PIN. Ajan oturumundan da istenebilir: kararı kullanıcı verir (pencere, terminal ya da Telegram)."""
    from . import duzey
    return _insan_onayi(root, now, baslik, metin, {
        "tur": "cihaz", "komut": komut, "duzey": duzey.PIN if komut.startswith(_CIHAZ_PIN) else duzey.DUGME},
        f"bellek cihaz: bu değişiklik insan onayı ister; kendi terminalinde çalıştır: ./bellek {komut}",
        "cihaz_non_interactive")


def _cihaz_satir(d: dict) -> str:
    k = d["kimlik"]
    ad = k.get("ad") or "(adsız)"
    t = "misafir" if k["misafir"] else ("tanıtıldı" if k["tanitildi"] else "TANITILMADI (`bellek cihaz tanit --ad <ad>`)")
    lines = [f"bu cihaz: {ad} · {k['id']} · {t}",
             f"rol: {d['rol']}" + ("" if d["yonetici_secili"] else " (yönetici seçilmedi: her cihaz her işi yapar)"),
             f"mod: {d['mod']}", f"özel kayıt: {'izinli' if d['ozel_izinli'] else 'KAPALI'}"]
    if d.get("hata"):
        lines.append(f"UYARI: {d['hata']}")
    return "\n".join(lines)



def _cihaz_yedek_oto(root: Path) -> None:
    """Senkron öncesi cihaz yedeği tazelemesi (S-132): kurulmamışsa sessiz; hata senkronu durdurmaz."""
    from . import cihazyedek
    try:
        now = utcnow()
        pre = _guard_pre(root)
        res = cihazyedek.otomatik(root, now)
        if res.get("yazilan"):
            _engine_commit(root, now, f"bellek: cihaz yedeği tazelendi ({res.get('cihaz')})", pre,
                           (cihazyedek.DIZIN + "/",))
    except Exception as e:  # noqa: BLE001 - yedek senkronu düşürmez
        print(f"bellek: cihaz yedeği alınamadı ({type(e).__name__}: {str(e)[:160]})", file=sys.stderr)


def _cihaz_parcalari_geri(root: Path, tanitildi: bool, secim: str | None) -> None:
    """Setup adımı (S-134): yeni klonda kasadaki cihaz parçalarını yerine koyar. Hata setup'ı durdurmaz."""
    from . import cihazyedek as cy
    try:
        res = cy.kurulumda_geri(root, tanitildi, secim)
    except (cy.YedekHata, OSError, ValueError) as e:
        print(f"  cihaz parçaları: kurulamadı ({str(e)[:160]})")
        return
    if res.get("atlandi"):
        if not res.get("sessiz"):
            print(f"  cihaz parçaları: {res['atlandi']}")
        return
    print(f"  cihaz parçaları ({res['cihaz']}): {len(res['konan'])} dosya kondu, {res['ayni']} zaten aynı"
          + (f", {len(res['atlanan'])} farklı olduğu için dokunulmadı" if res["atlanan"] else ""))
    for x in res["diger"]:
        print(f"    {x}")
    if res["birimler"]:
        print("    servis birimleri geri kondu, etkinleştirilmedi: systemctl --user daemon-reload; "
              "systemctl --user enable --now " + " ".join(b for b in res["birimler"] if not b.endswith("@.service")))


def cmd_cihaz(args) -> int:
    """`bellek cihaz durum|tanit|liste|ad|cikar|yonetici-ol|mod|ozel` (çok cihazlı bellek, P1)."""
    from . import cihaz
    root = find_vault(args.vault)
    now = utcnow()
    op = args.op
    deger = getattr(args, "deger", None)
    try:
        if op == "durum":
            d = cihaz.durum(root)
            _out(args, d, _cihaz_satir(d))
            return 0
        if op == "liste":
            rows = cihaz.liste(root)
            lines = [f"{'*' if r['bu_cihaz'] else ' '} {r.get('ad') or '-'} · {r['id']} · {r['rol']}"
                     + (" · ÇIKARILDI" if r["durum"] == cihaz.CIKARILDI else "")
                     + (" · misafir" if r["misafir"] else "")
                     + f" · motor {r.get('motor') or '?'} · son görülme {r.get('son_gorulme') or 'bilinmiyor'}"
                     for r in rows] or ["kayıtlı cihaz yok (`bellek cihaz tanit --ad <ad>`)"]
            _out(args, {"cihazlar": rows, "mod": cihaz.mod(root)}, "\n".join(lines))
            return 0
        if op == "tanit":
            pre = _guard_pre(root)
            res = cihaz.tanit(root, now, ad=args.ad or deger,
                              surekli_acik=True if args.surekli_acik else None)
            k = res["kimlik"]
            if res.get("yazildi"):
                _engine_commit(root, now, f"bellek: cihaz tanıtıldı ({k.get('ad') or k['id']})", pre, (res["yol"],))
            msg = (f"cihaz {'tanıtıldı' if res['yeni'] else 'kaydı tazelendi'}: {k.get('ad') or '-'} · {k['id']}"
                   + (" (misafir)" if k["misafir"] else "")
                   + ("" if args.ad or deger or not res["yeni"] else
                      "\nGeçici ad verildi; adlandır: `bellek cihaz ad <ad>`"))
            _out(args, res, msg)
            return 0
        if op == "ad":
            yeni = args.ad or deger
            if not yeni:
                print("bellek cihaz ad: yeni ad gerekir (`bellek cihaz ad <ad>`)", file=sys.stderr)
                return 2
            pre = _guard_pre(root)
            res = cihaz.ad_degistir(root, now, yeni)
            if res.get("yazildi"):
                _engine_commit(root, now, f"bellek: cihaz adı {res['onceki']} → {yeni}", pre, (res["yol"],))
            _out(args, res, f"cihaz adı: {res['onceki']} → {yeni}")
            return 0
        if op == "ozel":
            if deger not in ("ac", "kapat"):
                print("bellek cihaz ozel: `ac` (insan onayı) ya da `kapat`", file=sys.stderr)
                return 2
            k = cihaz.kimlik()
            if deger == "ac" and not _cihaz_onay(
                    root, now, "bellek — özel kayıt izni",
                    f"Bu cihaz ({k.get('ad') or k['id']}) private ve kişisel kayıtları indeksleyip karta ve aramaya "
                    "koyabilsin mi?" + (" Bu bir MİSAFİR (geçici) ortamdır." if k["misafir"] else ""),
                    "cihaz ozel ac"):
                return 1
            pre = _guard_pre(root)
            res = cihaz.ozel_yaz(root, deger == "ac")
            _engine_commit(root, now, f"bellek: cihaz {k['id']} özel kayıt {'açık' if deger == 'ac' else 'kapalı'}",
                           pre, ("policy.json",))
            _out(args, res, f"özel kayıt bu cihazda {'İZİNLİ' if deger == 'ac' else 'KAPALI'} (policy.json)")
            return 0
        if op == "yonetici-ol":
            k = cihaz.kimlik()
            onceki = cihaz.ayar(root).get("yonetici")
            if onceki and onceki == k["id"]:
                print("bellek cihaz: bu cihaz zaten yönetici")
                return 0
            if k["misafir"] or not k["tanitildi"]:
                raise cihaz.CihazError("misafir cihaz yönetici olamaz" if k["misafir"]
                                       else "bu cihaz tanıtılmamış: önce `bellek cihaz tanit --ad <ad>`")
            if not _cihaz_onay(root, now, "bellek — yönetici cihaz",
                               f"Bu cihaz ({k.get('ad') or k['id']}) yönetici olsun mu? Gece LLM'i, bakım, motor "
                               "güncellemesi ve ana dal yalnız yöneticide çalışır."
                               + (f" Şimdiki yönetici: {onceki}." if onceki else ""), "cihaz yonetici-ol"):
                return 1
            pre = _guard_pre(root)
            res = cihaz.yonetici_yaz(root, now)
            _engine_commit(root, now, f"bellek: yönetici cihaz → {k.get('ad') or k['id']}", pre,
                           ("policy.json", f"{cihaz.KAYIT_DIR}/{k['id']}.json"))
            _out(args, res, f"yönetici: {k.get('ad') or '-'} · {k['id']} (policy.json; depoyla öbür cihazlara gider)")
            return 0
        if op == "cikar":
            if not deger:
                print("bellek cihaz cikar: cihaz adı ya da kimliği gerekir", file=sys.stderr)
                return 2
            r = cihaz.bul(root, deger)
            if r is None:
                raise cihaz.CihazError(f"cihaz bulunamadı: {deger!r}")
            if not _cihaz_onay(root, now, "bellek — cihaz çıkarma",
                               f"{r.get('ad') or r['id']} ({r['id']}) cihazı çıkarılsın mı? Kaydı kapanır. Asıl kesme, "
                               "o cihazdaki GitHub belirtecini iptal etmektir.", f"cihaz cikar {deger}"):
                return 1
            pre = _guard_pre(root)
            res = cihaz.cikar(root, now, deger)
            if not res["zaten"]:
                _engine_commit(root, now, f"bellek: cihaz çıkarıldı ({r.get('ad') or r['id']})", pre, (res["yol"],))
            _out(args, res, f"cihaz {'zaten ' if res['zaten'] else ''}çıkarıldı: {r.get('ad') or '-'} · {r['id']}"
                            "\nGitHub belirtecini o cihazda iptal etmeyi unutma.")
            return 0
        if op == "mod":
            if deger not in cihaz.MODLAR:
                d = cihaz.ayar(root)
                _out(args, d, f"mod: {d['mod']} (değiştir: `bellek cihaz mod {'|'.join(cihaz.MODLAR)}`)")
                return 0 if deger is None else 2
            if cihaz.mod(root) == deger:
                print(f"bellek cihaz: mod zaten {deger}")
                return 0
            a = cihaz.ayar(root)
            if deger == "dalli" and not a["yonetici"]:
                raise cihaz.CihazError("dallı mod için önce bir yönetici seç: yönetici olacak cihazda "
                                       "`bellek cihaz yonetici-ol`")
            if not _cihaz_onay(root, now, "bellek — senkron modu",
                               f"Senkron modu {a['mod']} → {deger} olsun mu? Bütün cihazlara depoyla gider.",
                               f"cihaz mod {deger}"):
                return 1
            pre = _guard_pre(root)
            res = cihaz.mod_yaz(root, deger)
            _engine_commit(root, now, f"bellek: senkron modu {a['mod']} → {deger}", pre, ("policy.json",))
            _out(args, res, f"senkron modu: {deger} (policy.json)")
            return 0
    except cihaz.CihazError as e:
        print(f"bellek cihaz {op}: {e}", file=sys.stderr)
        return 1
    print(f"bellek cihaz: bilinmeyen işlem {op!r}", file=sys.stderr)
    return 2


def _kasa_kaynak(args) -> Path:
    """`kasa tasi` kaynağı: --vault, BELLEK_VAULT, içinde bulunulan kasa ya da yapılandırma (taşınmış olsa da)."""
    return _find_vault_raw(getattr(args, "vault", None))


def cmd_kasa(args) -> int:
    """`bellek kasa tasi [HEDEF] [--kuru | --oto] | denetle | geri | temizle` (S-129, S-130, S-131): eski adlı
    kasayı ~/bellek-vault'a taşıma. Taşıma onay sormadan ve seçici çalışır; taşıma doğrulanınca eski klasör silinir."""
    from . import kasa
    now = utcnow()
    if args.op == "temizle":
        r = kasa.eski_sil(now)
        _out(args, r, "\n".join(kasa.silme_ozet(r)) or f"silinecek eski klasör yok ({r.get('neden', '')})")
        return 1 if r.get("durum") in ("ertelendi", "yarida") else 0
    if args.op == "denetle":
        d = kasa.denetle()
        _out(args, d, kasa.denetim_metni(d))
        return 0 if d["ok"] else 1
    if args.op == "geri":
        g = kasa._gunluk_oku()
        if not g or g.get("durum") not in ("tamam", "yaziliyor"):
            print("bellek kasa geri: geri alınacak bir kasa taşıması yok", file=sys.stderr)
            return 1
        if not _interactive_human():
            print(f"bellek kasa geri: yalnız kullanıcının kendi terminalinde çalışır (son taşıma: {g['eski']} → "
                  f"{g['yeni']}). Ajan bunu çalıştırmaz.", file=sys.stderr)
            return 3
        print(f"Son taşıma geri alınacak: kasa yeniden {g['eski']} olacak; {g['yeni']} silinmez, taşındı diye "
              "işaretlenir. Ayar dosyaları yedeklerinden geri konur.")
        if input("Onaylamak için GERI yaz: ").strip() != "GERI":
            print("vazgeçildi; hiçbir şey değişmedi")
            return 1
        try:
            r = kasa.geri(now)
        except kasa.KasaError as e:
            print(f"bellek kasa geri: {e}", file=sys.stderr)
            return 1
        lines = [f"geri alındı: kasa {r['kasa']}"] + [f"  geri konan: {x['yol']}" for x in r["geri_konan"]] \
            + [f"  ELLE BAK: {x}" for x in r["elle"]] + [f"  {n}" for n in r["notlar"]]
        _out(args, r, "\n".join(lines))
        return 0
    # tasi
    try:
        src = _kasa_kaynak(args)
    except SystemExit as e:
        print(e, file=sys.stderr)
        return 1
    hedef = Path(args.hedef) if args.hedef else None
    if getattr(args, "oto", False):
        r = kasa.otomatik_tasi(src, now, hedef=hedef)
        ozet = "\n".join(kasa.otomatik_ozet(r)) or f"otomatik taşıma gerekmiyor ({r.get('neden', '')})"
        if r.get("durum") == "gerek_yok":
            # S-131: daha önce taşınmış kasanın bekleyen eski klasörü. Bu çağrı taşıma da yaptıysa silmez: çağıran
            # (0.80 `update`) eski klasördeki motordan çalışıyor olabilir ve sonra o motordan modül yükler.
            sil = _kasa_eski_temizle(src)
            if sil:
                r["kasa_eski"] = sil
                ozet += "".join(f"\n{ln}" for ln in kasa.silme_ozet(sil))
        _out(args, r, ozet)
        return 1 if r.get("durum") == "yarida" else 0
    p = kasa.plan(src, hedef, izlenmeyen_kalsin=args.izlenmeyen_kalsin)
    if args.kuru:
        _out(args, p, kasa.plan_metni(p))
        return 1 if p["engeller"] else 0
    if p["engeller"]:
        _out(args, p, kasa.plan_metni(p))
        return 1
    try:
        r = kasa.uygula(src, hedef, now, izlenmeyen_kalsin=args.izlenmeyen_kalsin)
    except kasa.KasaError as e:
        print(f"bellek kasa tasi: {e}", file=sys.stderr)
        return 1
    lines = [f"taşındı: {r['eski']} → {r['yeni']}", "yeni yola çevrilen ayar dosyaları (yedekli):"]
    lines += [f"  - {k['yol']} ({k['ne']})" for k in r["dosyalar"]] or ["  (yok)"]
    lines += [f"  {n}" for n in r["notlar"]]
    lines += [f"uyarı: {u}" for u in r["uyarilar"]]
    if args.eski_kalsin or kasa.eski_kalsin():
        lines += ["", f"Eski klasör {r['eski']} istendiği için duruyor; silmek için: ./bellek kasa temizle",
                  "Geri almak için: ./bellek kasa geri"]
    else:
        sil = kasa.eski_sil_calistir(Path(r["yeni"]), utcnow())
        r["kasa_eski"] = sil
        lines += [""] + kasa.silme_ozet(sil)
    lines += [f"Şimdi: cd {r['yeni']} && ./bellek kasa denetle · açık ajan oturumlarını yeni klasörde yeniden aç."]
    _out(args, r, "\n".join(lines))
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="bellek", description="Markdown-kanonik, deterministik ajan hafızası",
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", action="version", version=f"bellek {__version__}\n{ATIF}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def p(name, fn, help_):
        sp = sub.add_parser(name, help=help_)
        sp.add_argument("--vault")
        sp.add_argument("--json", action="store_true")
        sp.set_defaults(fn=fn)
        return sp

    s = p("init", cmd_init, "vault oluştur")
    s.add_argument("path", nargs="?")
    s.add_argument("--default", action="store_true", help="~/.config/bellek/config.json'a varsayılan vault olarak yaz")

    s = p("write", cmd_write, "kayıt yaz (tek yazma yolu)")
    s.add_argument("--kind", required=True, choices=schema.KINDS)
    s.add_argument("--text", required=True)
    s.add_argument("--body")
    s.add_argument("--body-file")
    s.add_argument("--scope")
    s.add_argument("--source-type", required=True, choices=schema.SOURCE_TYPES)
    s.add_argument("--ref", required=True)
    s.add_argument("--quote")
    s.add_argument("--entity")
    s.add_argument("--attribute")
    s.add_argument("--agent")
    s.add_argument("--supersedes", action="append")
    s.add_argument("--state", choices=schema.TASK_STATES)
    s.add_argument("--due")
    s.add_argument("--pattern")
    s.add_argument("--why-wrong")
    s.add_argument("--applies-to", action="append")
    s.add_argument("--topic", help="konu (preference/lesson): kartta dizine iner, konu geçince tam gelir (ör. agy); "
                                        "başka türde etiket olarak saklanır")
    s.add_argument("--tag", action="append", help="eşanlamlı/anahtar etiket (aranabilir); 2-5 öner")
    s.add_argument("--private", action="store_true", help="otomatik bağlama hiç girmez; yalnız --include-private ile")
    s.add_argument("--evidence", action="append", help="kanıt yolu/URL")
    s.add_argument("--skill-json")
    s.add_argument("--session")
    s.add_argument("--authored-by", default="agent", choices=("agent", "user"))

    for name, action in (("dispute", "dispute"), ("archive", "archive"), ("restore", "restore")):
        s = p(name, lambda a, act=action: _status_decision(a, act), f"kayıt için {action} kararı yaz")
        s.add_argument("id")
        s.add_argument("--reason", required=True)
        s.add_argument("--code")

    s = p("unut", cmd_forget, "kaydı unut: varsayılan gizle (tombstone); --tamamen yalnız terminalden siler")
    s.add_argument("id")
    s.add_argument("--neden", required=True, help="gerekçe (kayda YAZILMAZ: tombstone unutulan içeriği tekrarlamaz)")
    s.add_argument("--code", help="gerekçe kategorisi (tombstone'a reason_code olarak yazılır)")
    s.add_argument("--tamamen", action="store_true",
                   help="not dosyasını sil ve git geçmişi runbook'unu bas; yalnız etkileşimli terminal")

    s = p("konu", cmd_konu, "konu katmanı: listele | oner (konusuz kayda öneri) | ata <id>... --konu <konu|->")
    s.add_argument("op", nargs="?", choices=("oner", "ata"))
    s.add_argument("ids", nargs="*")
    s.add_argument("--konu")

    s = p("zincir", cmd_zincir, "süpersede zincirleri: liste (varsayılan; salt okunur) | birlestir <baş> "
                                "(kuru çalıştırma; --uygula yazar) (S-138)")
    s.add_argument("op", nargs="?", choices=("liste", "birlestir"))
    s.add_argument("id", nargs="?")
    s.add_argument("--esik", type=int, help="liste: bu uzunluk ve üstü (varsayılan chain_depth_warn)")
    s.add_argument("--uygula", action="store_true", help="birlestir: planı yaz (yoksa yalnız gösterir)")

    s = p("extra", cmd_extra, "isteğe bağlı ek paketler: guncelle | liste | ara <sözcük...> | goster <ad> | kur <ad> | otomatik")
    s.add_argument("op", choices=("guncelle", "liste", "ara", "goster", "kur", "otomatik"))
    s.add_argument("ad", nargs="?")
    s.add_argument("words", nargs="*")
    s.add_argument("--hedef", help="kur: kopyalanacak klasör (varsayılan: projeler klasörü/<ad>)")
    s.add_argument("--guncelle", action="store_true", help="kur: var olan hedefin üzerine paket dosyalarını yaz")

    s = p("task", cmd_task, "işler: add | set <id> --state | done <id> | list")
    s.add_argument("op", choices=("add", "done", "set", "list"))
    s.add_argument("text_or_id", nargs="?")
    s.add_argument("--state", choices=schema.TASK_STATES)
    s.add_argument("--due")
    s.add_argument("--owner")
    s.add_argument("--evidence", action="append")
    s.add_argument("--strict", action="store_true", help="kanıtsız kapatılamaz (completion contract)")
    s.add_argument("--cihaz", help="işi bir cihaza bırak (cihaz:<ad> etiketi); list: yalnız o cihazın işleri")
    s.add_argument("--body", help="add: adımlar ve ayrıntı (gövde); not sonradan elle düzenlenmez")
    s.add_argument("--body-file", help="add: gövdeyi dosyadan oku")
    s.add_argument("--scope")
    s.add_argument("--all", action="store_true")

    s = p("receipt", cmd_receipt, "oturum sonucunu kaynaklarıyla kaydet")
    s.add_argument("--summary")
    s.add_argument("--summary-file")
    s.add_argument("--ref", action="append")
    s.add_argument("--link", action="append")
    s.add_argument("--learned", help="kalıcı öğrenim (tek cümle)")
    s.add_argument("--session")
    s.add_argument("--scope")
    s = p("recap", cmd_recap, "son N günün olayları")
    s.add_argument("--days", type=int, default=7)
    p("views", cmd_views, "current/ insan görünümlerini üret")
    s = p("prefs", cmd_prefs, "bağlam modu: normal | ekonomik | manuel")
    s.add_argument("mode", nargs="?", choices=("normal", "ekonomik", "manuel"))
    s.add_argument("--short-ids", choices=("on", "off"), help="kartta ve kanca bağlamında kısa kimlik [@xxxx] (S-88/S-107; varsayılan açık)")
    s.add_argument("--dikkat", choices=("on", "off"), help="kartta bekleyen dikkat satırı (S-106; varsayılan açık)")
    s.add_argument("--sistem-kontrol", choices=("on", "off"), help="kartta tek seferlik GPU sistem kontrolü satırı (S-111; varsayılan açık)")
    s.add_argument("--reply-language", metavar="DİL",
                   help="yanıt dili (ör. Turkish): kartın en üst satırına girer, soru başka dilde olsa da uyulur; "
                        "off kaldırır (yoksa yanıt dilini belirten etiketli kayıttan bulunur)")

    s = p("recall", cmd_recall, "ara")
    s.add_argument("query")
    s.add_argument("--scope")
    s.add_argument("--agent")
    s.add_argument("--isolate", action="store_true", help="yalnız bu ajanın kayıtları (mühürlü oy)")
    s.add_argument("--kinds")
    s.add_argument("--limit", type=int)
    s.add_argument("--as-of", help="ISO-8601 UTC: o andaki geçerli hafıza")
    s.add_argument("--explain", action="store_true")
    s.add_argument("--strict", action="store_true", help="kancanın kullandığı sıkı kapı (varsayılan: açık sorgu modu)")
    s.add_argument("--include-private", action="store_true")
    s.add_argument("--no-vector", action="store_true", help="isteğe bağlı vektör katmanını bu sorguda kapat (S-79)")

    s = p("sistem", cmd_sistem, "donanım, GPU, vektör durumu ve S-83 kıyası (salt okunur; --yeniden önbelleği tazeler) (S-111)")
    s.add_argument("--yeniden", action="store_true",
                   help="donanımı yeniden tara, .index/sistem.json önbelleğini güncelle ve tek seferlik kart notunu yeniden kur")
    s.add_argument("--tara", action="store_true", help=argparse.SUPPRESS)

    s = p("vektor", cmd_vektor, "isteğe bağlı vektör (gömme) araması: kur / durum / serve / kapat / kaldir (S-79)")
    s.add_argument("op", choices=("kur", "durum", "serve", "kapat", "kaldir"))
    s.add_argument("--python", help="kur: sanal ortamın Python'u (varsayılan: bu Python)")
    s.add_argument("--gpu", action="store_true", help="kur: NVIDIA GPU ile (CUDA 13; açılmazsa CPU). Yalnız `kur`: CPU'ya döner")
    s.add_argument("--vcredist", action="store_true", help="kur (Windows): eksikse Microsoft Visual C++ çalışma kitaplığını sormadan kur (yönetici onayı)")

    s = p("ses", cmd_ses, "isteğe bağlı Türkçe seslendirme (EMA Lightning, yerel OpenAI uyumlu sunucu): kur / durum / kaldir (S-84)")
    s.add_argument("op", choices=("kur", "durum", "kaldir"))
    s.add_argument("--python", help="kur: sanal ortamın Python'u (varsayılan: bu Python; 3.11+)")
    s.add_argument("--port", type=int, help="sunucu portu (varsayılan 8890; yalnız 127.0.0.1)")
    s.add_argument("--servissiz", action="store_true", help="kur: systemd servisi kurma, yalnız ortamı ve ayarı hazırla")

    s = p("show", cmd_show, "kaydı ve türetilmiş durumunu göster; birden çok kimlik (tam ya da @kısa, en çok 10) tek çağrıda")
    s.add_argument("id", nargs="+")
    s = p("card", cmd_card, "oturum kartını üret")
    s.add_argument("--breakdown", action="store_true", help="kartın karakter dökümü (önek/kimlik/metin payı; metin basılmaz)")
    s.add_argument("--ozet", action="store_true", help="kartta birleşik gösterilen kurallar ve asılları")
    s.add_argument("--ozet-sil", metavar="ID", help="kaydı içeren özeti kaldır, asıl satırlara dön (yeniden birleştirilmez)")
    s.add_argument("--short-ids", choices=("on", "off"), help="bu çağrı için kısa kimliği zorla (prefs'e yazmaz; önizleme)")
    s.add_argument("--scope")
    s.add_argument("--agent")
    s = p("index", cmd_index, "indeks: rebuild | status | catch-up")
    s.add_argument("op", choices=("rebuild", "status", "catch-up"))
    s = p("doctor", cmd_doctor, "sağlık denetimi")
    s.add_argument("--fix-safe", action="store_true")
    s.add_argument("--adopt", nargs="+", metavar="ID",
                   help="log karşılığı olmayan (yazım çöküşünden kalan) notu benimse; yalnız etkileşimli terminal")
    s = p("openchamber", cmd_openchamber, "OpenChamber/OpenCode ayarlarının bellek'le uyumu")
    s.add_argument("--uygula", action="store_true", help="önerilen bütün OpenChamber/OpenCode ayarlarını kur (sizin değiştirdikleriniz dahil), yabancı araçlı küresel skill'leri yasakla")
    s.add_argument("--oto", action="store_true", help="sessiz otomatik kurulum (oturum başı kancası çağırır; sizin değiştirdiğinize dokunmaz)")
    s = p("ortak", cmd_ortak, "CLI'lar arası ortak MCP sunucuları ve skill'ler (OpenCode, Claude Code, agy)")
    s.add_argument("--uygula", action="store_true", help="eksik MCP/skill'i öteki CLI'lara ekle (var olanın üzerine yazmaz)")
    s = p("night", cmd_night, "gece turu")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--llm", action="store_true", help="LLM denetimi: benzer çiftleri iki modelle değerlendir, ikisi de 'aynı olgu' derse arşivle")
    s.add_argument("--bakim", action="store_true",
                   help="--llm ile: yalnız kart ve doktor bakımı (gün içi bakım turu; yinelenme denetimi yok, S-125)")
    s.add_argument("--env-file", help="ortamı bu dosyadan yükle (gece.env; Windows/macOS zamanlayıcısı kullanır)")
    s = p("gece", cmd_gece, "zamanlanmış gece LLM denetimi: kur / durum / kaldir / bakim (gün içi bakım turu) "
                            "/ ozet-model (S-67, S-107, S-108, S-125, S-156)")
    s.add_argument("op", choices=("kur", "durum", "kaldir", "bakim", "ozet-model"))
    s.add_argument("deger", nargs="?", help="ozet-model: kart özeti için 'cli:model' (opencode, claude, agy); '-' gece "
                                            "arka ucuna döner; verilmezse seçimi gösterir")
    s.add_argument("--tazele", action="store_true", help="durum: kalan uyarıları doctor'u şimdi çalıştırarak ölç")
    s.add_argument("--kapat", action="store_true", help="bakim: gün içi bakım turunu kaldır")
    s.add_argument("--cli", choices=("opencode", "claude"), help="kur: CLI arka ucunu zorla (verilmezse otomatik: opencode → claude)")
    s.add_argument("--base", help="kur: alternatif OpenAI uyumlu uç nokta URL'si (BELLEK_LLM_BASE)")
    s.add_argument("--model", help="kur: model adı (CLI: --model; uç nokta: sohbet/kart modeli)")
    s.add_argument("--key-env", help="kur: API anahtarını bu ortam değişkeninden okuyup 0600 dosyaya yazar")
    s.add_argument("--key-file", help="kur: API anahtarını içeren mevcut 0600 dosya yolu (vault dışında)")
    s.add_argument("--provider", help="kur: OpenCode kimlik deposu hesap adı (BELLEK_LLM_PROVIDER)")
    s.add_argument("--saat", default="03:30", help="kur: günlük çalışma saati HH:MM (varsayılan 03:30)")
    s.add_argument("--zincir", help="kur: yedek zinciri, sırayla denenir: 'opencode:hesap/model, opencode:hesap2/model, "
                                    "claude:sonnet' (bir halka düşerse sonraki; --cli/--model yerine)")
    s.add_argument("--timeout", type=int, help="kur: tek LLM çağrısı zaman aşımı, saniye (BELLEK_LLM_TIMEOUT)")
    s = p("proposals", cmd_proposals, "öneriler: list | show <id> | approve <id> | reject <id> | revive <id>")
    s.add_argument("op", choices=("list", "show", "approve", "reject", "revive"))
    s.add_argument("id", nargs="?")
    s.add_argument("--reason")
    s.add_argument("--all", action="store_true")
    s.add_argument("--kanal", choices=("telegram",),
                   help="approve/reject: etkileşimsiz insan kanalı (Telegram düğmesi); ajan ortamında RET")
    s.add_argument("--kimlik", help="--kanal ile: kararı veren kullanıcının kanal kimliği (sayısal)")
    s = p("projects", cmd_projects, "proje kayıt defteri: add | list | which | dir")
    s.add_argument("op", choices=("add", "list", "which", "dir"))
    s.add_argument("id", nargs="?")
    s.add_argument("--path", action="append")
    s.add_argument("--title")
    s = p("otonom", cmd_otonom, "onay soran işleri sormadan yap (uzak sunucu, SSH, Telegram, kendi ajanın): "
                                 "durum | ac [--pin] | kapat; varsayılan kapalı")
    s.add_argument("op", choices=("durum", "ac", "kapat"))
    s.add_argument("--pin", action="store_true", help="ac: PIN düzeyindeki işleri de sormadan yap")
    s = p("uzak-onay", cmd_uzak_onay, "ekrandaki onayları Telegram'dan vermek (tek dokunuş; geri alınamaz işlerde PIN): "
                                       "durum | kur | kapat | bekleyenler; varsayılan kapalı, yalnız kullanıcı "
                                       "terminalinden açılır")
    s.add_argument("op", choices=("durum", "kur", "kapat", "bekleyenler"))
    s.add_argument("--sohbet", action="append", help="kur: izinli Telegram sohbet kimliği (tekrarlanabilir)")
    s.add_argument("--omur", type=int, help="kur: istek ömrü, saniye (60–1800, varsayılan 600)")
    for ad_ in ("iste", "github-yaz"):
        s = p(ad_, cmd_iste, "onay gereken komutu kullanıcıya sorar (pencere, terminal ya da Telegram; düzeyi motor "
                             "belirler: onaysız / tek dokunuş / PIN), onaylanırsa bir kez çalıştırır"
              if ad_ == "iste" else "`iste`nin eski adı")
        s.add_argument("--neden", help="onay sorusunda gösterilecek somut gerekçe (zorunlu)")
        s.add_argument("komut", nargs=argparse.REMAINDER,
                       help="`--` sonrası komut; bileşik kabuk komutu tek (tırnaklı) argüman olarak verilir")
    s = p("pin", cmd_pin, "geri alınamaz işlerin PIN'i: durum | kur (ilk kurulum ve değiştirme) | kaldir; kur/kaldir yalnız "
                          "kullanıcının kendi terminalinden")
    s.add_argument("op", choices=("durum", "kur", "kaldir"))
    s = p("yetki", cmd_yetki, "dar sudo yetkisi: durum | kur | calistir | kaldir | denetle; onaylı bakım "
                              "komutları şifresiz (şifre saklanmaz)")
    s.add_argument("op", choices=("durum", "kur", "calistir", "kaldir", "denetle"))
    s.add_argument("eylem", nargs="*")
    s.add_argument("--cikti", help="kurulum/kaldırma betiğinin yazılacağı dosya")
    s.add_argument("--neden", help="calistir: root işleminin somut gerekçesi (onay penceresinde gösterilir)")
    s.add_argument("--onaysiz", action="store_true", help="kur: her çalıştırmada kullanıcı onayı İSTEME (önerilmez)")
    s = p("skill", cmd_skill, "skill kayıtlarından SKILL.md üret · denetle: kurulu skill'lerin sapma denetimi")
    s.add_argument("op", nargs="?", choices=("denetle",),
                   help="denetle: kurulu skill dosyalarını baseline ile karşılaştır (salt okunur; sapmada çıkış 1)")
    s.add_argument("--baseline", action="store_true",
                   help="denetle: bugünkü skill ağacını kabul et ve .bellek/skill-baseline.json'a yaz; yalnız etkileşimli terminal")
    s = p("setup", cmd_setup, "taşınabilir vault: motoru göm + tüm hostları + skill'leri kur")
    s.add_argument("path", nargs="?")
    s.add_argument("--host", action="append", choices=("claude", "codex", "opencode", "kiro", "agy", "antigravity", "omp", "pi", "hermes"))
    s.add_argument("--python", help="kancalarda yorumlayıcı (varsayılan: python3; Windows: py -3)")
    s.add_argument("--no-git", action="store_true", help="vault'u git ile izleme (varsayılan: izle)")
    s.add_argument("--projects", help="proje çalışma klasörü (varsayılan: vault'un yanındaki bellek-projects/)")
    s.add_argument("--no-projects", action="store_true", help="proje çalışma klasörü oluşturma")
    s.add_argument("--no-vektor", action="store_true", help="kurulumda CPU vektör aramasını kurma (varsayılan: kur; BELLEK_VEKTOR=0 de atlar)")
    s.add_argument("--vektor", action="store_true", help="uyumluluk bayrağı (CPU vektör araması artık varsayılan açık)")
    s.add_argument("--global", dest="global_bridge", action="store_true", help="uyumluluk bayrağı (global köprü artık varsayılan açık; BELLEK_GLOBAL=0'ı da geçersiz kılar)")
    s.add_argument("--no-global", action="store_true", help="kurulumda global köprü kurma (varsayılan: makinede kurulu CLI'ler için .bak yedeğiyle kur; BELLEK_GLOBAL=0 de atlar)")
    s.add_argument("--no-gece", action="store_true", help="kurulumda gece LLM denetimini kurma (varsayılan: kur)")
    s.add_argument("--cihazdan", metavar="ID", help="kasadaki bu cihazın parçalarını (belirteçler, MCP, skill'ler) bu "
                   "cihaza kur; yeni klonda kasada tek cihaz varsa kendiliğinden kurulur")
    s.add_argument("--no-cihaz-parcalari", action="store_true", help="kasadaki cihaz parçalarını kurma")
    s.add_argument("--gece", action="store_true", help="uyumluluk bayrağı (gece LLM denetimi artık varsayılan açık)")
    s.add_argument("--no-openchamber", action="store_true", help="kurulumda OpenChamber çakışan araç ayarlarına dokunma (varsayılan: kuruluysa uygula)")
    s.add_argument("--vcredist", action="store_true", help="Windows: vektör için eksikse Microsoft Visual C++ çalışma kitaplığını kur (resmi paket, yönetici onayı)")
    s.add_argument("--dil", help="kullanıcının dili: tr, en ya da dilin adı (ör. Deutsch); Core.md ve yapılandırmaya yazılır")
    s.add_argument("--sihirbaz", action="store_true", help="etkileşimli kurulum sihirbazını zorla aç (dil → işletim sistemi → varsayılanlar)")
    s.add_argument("--sorusuz", action="store_true", help="terminalde bile sihirbazı açma; bayraklarla/varsayılanlarla kur")
    s.add_argument("--otonom", choices=("dugme", "pin", "kapali"), help="onay soran işleri sormadan yap; dugme: tek dokunuşluk "
                   "işler (yeni kasada varsayılan), pin: hepsi (yasaklar hariç), kapali: her onay sorulur")
    s = p("update", cmd_update, "gömülü motoru kaynaktan yenile (duman testi başarısızsa geri alır)")
    s.add_argument("--from", dest="source")
    s.add_argument("--check", action="store_true")
    p("rollback", cmd_rollback, "önceki gömülü motora dön")
    s = p("install", cmd_install, "host kancalarını kur")
    s.add_argument("--refresh", action="store_true", help="kurulu taşınabilir hostları ve skill'leri bu motorla yeniden yaz")
    s.add_argument("--host", action="append", choices=("claude", "codex", "opencode", "kiro", "agy", "antigravity", "omp", "pi", "hermes"))
    s.add_argument("--portable", action="store_true", help="gömülü motoru ve göreli yolları kullan")
    s.add_argument("--global", dest="global_bridge", action="store_true", help="vault dışı projeler için kullanıcı ayarına yaz")
    s.add_argument("--uninstall", action="store_true")
    s = p("import-vault", cmd_import, "Markdown vault'undan içe aktar (kaynak salt-okunur)")
    s.add_argument("old")
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--companion", action="store_true", help="Core/Kurallar/Last-Session/Threads dosyalarını pinned/ altına kopyala")
    p("export", cmd_export, "tüm kayıtları JSONL olarak dök")
    s = p("commit", cmd_commit, "vault'u git'e işle (yazma kilidi altında)")
    s.add_argument("-m", "--message")
    s.add_argument("--onayla", nargs="+", metavar="YOL",
                   help="motor komutu dışında değişen korumalı yolu (politika, günlük, motor, kanca), gizli bilgi "
                        "taşıyan/taranamayan dosyayı, motor dışı commit'in şüphelisini ya da `taban`ı bilerek "
                        "onayla ve commit'e al; yalnız etkileşimli terminal")
    s.add_argument("--kanal", choices=("telegram",),
                   help="--onayla: etkileşimsiz insan kanalı (Telegram düğmesi); ajan ortamında RET")
    s.add_argument("--kimlik", help="--kanal ile: onayı veren kullanıcının kanal kimliği (sayısal)")
    s.add_argument("--geri-al", nargs="+", metavar="YOL",
                   help="motor komutu dışında değişen korumalı yolu ya da elle değişmiş notu geri al: commit'lenmemişse "
                        "HEAD'deki hâline, doctor'un gösterdiği motor dışı commit/D14 bulgusuysa güvenilen içeriğe "
                        "döndürüp motorla commit'le; ajan da çalıştırabilir, günlük geri alınmaz")
    s = p("devret", cmd_devret, "işi öteki CLI'ye ver (claude ↔ opencode ↔ agy); sonuç döner, devir hafızaya yazılır")
    s.add_argument("--to", required=True, choices=("claude", "opencode", "agy"))
    s.add_argument("gorev", nargs="*", help="görev metni (gereken bağlamı içersin); --review'da tanım (spec)")
    s.add_argument("--model", help="claude: sonnet/opus/…; opencode: sağlayıcı/model; agy: model kimliği (`agy models`)")
    s.add_argument("--mode", choices=("oku", "yaz"), default="oku",
                   help="oku (varsayılan): salt okunur, yalnız okuma/arama araçları; Bash dahil yazabilen araç ve MCP "
                        "yok (agy: plan modu); yaz: başsız geniş yetkiyle düzenler ve komut çalıştırır (claude acceptEdits, "
                        "opencode --auto, agy Auto; agy her zaman --sandbox)")
    s.add_argument("--devam", metavar="OTURUM", help="önceki devrin oturumunu sürdür (iş birliği)")
    s.add_argument("--timeout", type=int)
    s.add_argument("--cwd", help="devredilen CLI'nin çalışma dizini (varsayılan: şimdiki)")
    s.add_argument("--scope")
    s.add_argument("--session")
    s.add_argument("--no-record", action="store_true", help="devri hafızaya yazma")
    s.add_argument("--review", action="store_true",
                   help="taze bağlamlı kod incelemesi: tanım + diff + test çıktısı salt okunur (oku) yeni bir oturuma "
                        "gider; oturum geçmişi ve hafıza kartı gitmez; sonuç BLOCKING / NON-BLOCKING / TESTS MISSING / "
                        "VERDICT: PASS|FAIL (çıkış 0 yalnız PASS)")
    s.add_argument("--spec", metavar="DOSYA", help="--review: tanım dosyası (yoksa görev metni tanımdır)")
    s.add_argument("--diff", metavar="ARALIK",
                   help="--review: git aralığı (ör. HEAD~1, main...HEAD); varsayılan: çalışma ağacı vs HEAD "
                        "(izlenmeyen dosyalar dahil), temizse dalda main...HEAD")
    s.add_argument("--test", metavar="KOMUT", help="--review: önce proje klasöründe çalışacak test komutu; çıktının sonu istemde")
    s.add_argument("--test-output", metavar="DOSYA", help="--review: hazır test çıktısı dosyası")
    s.add_argument("-d", "--dir", metavar="KLASÖR", help="--review: proje (git) klasörü; inceleyici burada çalışır "
                                                       "(varsayılan: --cwd ya da şimdiki)")
    s = p("git", cmd_git, "vault git takibi: init (başlat) | status (bekleyen + son commit'ler) | remote (uzak adres)")
    s.add_argument("op", choices=("init", "status", "remote"))
    s.add_argument("url", nargs="?", help="remote: uzak depo adresi (private olmalı)")
    s.add_argument("--name", default="origin", help="remote: uzak ad (varsayılan: origin)")
    s = p("sync", cmd_sync, "çok cihazlı senkron: getir + birleştir + indeksle; gönderim yalnız terminalden")
    s.add_argument("--kontrol", action="store_true", help="yalnız getir ve ne olacağını bildir (birleştirme/push yok)")
    s.add_argument("--remote", help="uzak ad (varsayılan: origin)")
    s.add_argument("--no-push", action="store_true", help="getir/birleştir, gönderme (push)")
    s.add_argument("--otomatik", action="store_true",
                   help="kanca için: onaylıysa (policy.json) TTY olmadan gönderir; private doğrulanır")
    s.add_argument("--gecikme", type=int, default=0, metavar="SN",
                   help="yalnız --otomatik ile: önce SN saniye bekle (kuyruk ucu; kanca aralığı dolunca son commit'ler de gitsin)")
    s.add_argument("--zamanli", action="store_true",
                   help="yönetici zamanlayıcısı için: yalnız dallı modda yönetici cihazda --otomatik çalışır, başka yerde sessiz çıkar")
    s.add_argument("--zamanlayici", choices=("kur", "kaldir", "durum"),
                   help="yöneticinin birleştirme zamanlayıcısı (kur: yalnız terminalden, dallı mod + yönetici)")
    s.add_argument("--aralik", type=int, metavar="DK",
                   help="--zamanlayici kur ile: kaç dakikada bir (5-60, varsayılan 10); yeniden kurmak aralığı değiştirir")
    s = p("guncelleme", cmd_guncelleme,
          "yeni sürüm bildirimi: durum | kontrol | ac | kapat [--depo URL] | uygula (onaydan sonra pull + update + doctor)")
    s.add_argument("op", nargs="?", default="durum", choices=("durum", "kontrol", "ac", "kapat", "uygula"))
    s.add_argument("--depo", help="kontrol edilecek genel depo adresi (https://...)")
    s = p("kasa", cmd_kasa, "kasa klasörü: tasi [HEDEF] (eski ~/bellek → ~/bellek-vault; --kuru plan, "
                             "--oto otomatik geçiş) | denetle | geri | temizle (doğrulanan taşımanın eski klasörünü sil)")
    s.add_argument("op", choices=("tasi", "denetle", "geri", "temizle"))
    s.add_argument("hedef", nargs="?", help="tasi: yeni kasa yeri (varsayılan ~/bellek-vault)")
    s.add_argument("--kuru", action="store_true", help="tasi: yalnız planı göster (hiçbir şeye yazmaz)")
    s.add_argument("--oto", action="store_true",
                   help="tasi: yalnız eski ~/bellek kasasını sorusuz otomatik taşı (aday değilse dokunmaz)")
    s.add_argument("--eski-kalsin", action="store_true",
                   help="tasi: taşımadan sonra eski klasörü silme (BELLEK_KASA_ESKI_KALSIN=1 ile aynı)")
    s.add_argument("--izlenmeyen-kalsin", action="store_true",
                   help="tasi: git'in izlemediği dosyalar eski klasörde kalsın (yoksa taşıma durur)")
    s = p("senkron", cmd_senkron, "otomatik senkron: durum | otomatik --ac (insan onayı) | --kapat | hedef [--sabitle]")
    s.add_argument("op", choices=("durum", "otomatik", "hedef"))
    s.add_argument("--sabitle", action="store_true",
                   help="hedef: şimdiki depoyu gönderim hedefi olarak sabitle (yalnız kendi terminalinden)")
    s.add_argument("--ac", action="store_true", help="otomatik senkronu AÇ (insan onayı: TTY ya da --bekle)")
    s.add_argument("--kapat", action="store_true", help="otomatik senkronu KAPAT (onaysız; kapatmak güvenli)")
    s.add_argument("--bekle", action="store_true", help="onay penceresini ayrık süreçte SÜRESİZ aç")
    s.add_argument("--remote", help="uzak ad (varsayılan: policy'deki/`origin`)")
    s = p("github", cmd_github, "GitHub yedeği: kur (private depo + otomatik senkron) | baglan | durum")
    s.add_argument("op", nargs="?", default="durum", choices=("kur", "baglan", "durum"))
    s.add_argument("slug", nargs="?", help="baglan: sahip/depo")
    s.add_argument("hedef", nargs="?", help="baglan: klon hedefi (varsayılan ~/bellek-vault)")
    s.add_argument("--depo", help="kur: depo adı (varsayılan bellek-vault)")
    s.add_argument("--sahip", help="kur: GitHub kullanıcı/organizasyon (varsayılan: giriş yapan)")
    s.add_argument("--remote", help="kur: uzak ad (varsayılan origin)")
    s.add_argument("--aciklama", help="kur: depo açıklaması")
    s.add_argument("--bekle", action="store_true",
                   help="onay penceresini ayrık süreçte SÜRESİZ aç (bilgisayardan uzaktayken)")
    p("status", cmd_status, "pano: sayaçlar, recall, enjeksiyon")
    s = p("kullanim", cmd_kullanim, "kullanım raporu: kayıt başına kart/istem/recall görünmesi, hiç görünmeyen kurallar (salt okuma)")
    s.add_argument("--days", type=int, default=14, help="pencere (gün, varsayılan 14)")
    s.add_argument("--limit", type=int, default=20, help="metin çıktısında liste başına satır (varsayılan 20; --json hepsini verir)")
    s = p("serve", cmd_serve, "yerel ingest/recall sunucusu (127.0.0.1, token korumalı)")
    s.add_argument("--port", type=int, default=8765)
    s = p("advise", cmd_advise, "isteğe bağlı danışman: kaydı alıntılarıyla değerlendir (asla yazmaz)")
    s.add_argument("id")
    s = p("backfill", cmd_backfill, "Claude Code oturum geçmişinden deterministik episode üret")
    s.add_argument("--dir", help="~/.claude/projects/<proje> klasörü (varsayılan: bulunulan dizinin)")
    s.add_argument("--dry-run", action="store_true")
    s = p("backup", cmd_backup, "authored içeriği tar.gz + SHA-256 manifest olarak yedekle")
    s.add_argument("--out")
    s = p("canary", cmd_canary, "yedeği boş dizine aç, doğrula, 8 spot kontrol (yedek çalışıyor mu)")
    s.add_argument("archive")
    s.add_argument("--target")
    s.add_argument("--self-test", action="store_true")
    s = p("gizlilik", cmd_gizlilik, "push öncesi kontrol: git'te izlenen sır, mutlak ev yolu, e-posta (salt okunur)")
    s.add_argument("--path", metavar="DIZIN",
                   help="vault yerine verilen git deposunu tara (alt dizin verilirse depo kökü; vault gerekmez)")
    s.add_argument("--gonderilecek", nargs="?", const="", default=None, metavar="UZAK",
                   help="yalnız uzağa henüz gönderilmemiş nesneleri tara (gönderim kapısının taradığı; ad verilmezse varsayılan uzak)")
    s.add_argument("--temizle", action="store_true",
                   help="uzağa gönderilmemiş commit'lerdeki izlenen log/*.jsonl sırlarını [GIZLI] ile maskele (yedek dal tutar)")
    s = p("hata", cmd_hata, "bellek iç hataları: liste, goster, bildir (GitHub issue taslağı), cozuldu")
    s.add_argument("op", nargs="?", default="liste", choices=("liste", "goster", "bildir", "cozuldu"))
    s.add_argument("id", nargs="?")
    s.add_argument("--kanit", default="", help="cozuldu git_fail | failopen:<yer>: sorunun düzeldiğini gösteren ölçüm (zorunlu)")
    s.add_argument("--cevrimdisi", action="store_true", help="bildir: aynı hatalı issue için GitHub araması yapma")
    s = p("ders", cmd_ders, "ders: denetle (ders ↔ kanıt, salt okunur; eşleme .bellek/ders-esleme.json) | sina "
                            "(ders davranışı değiştiriyor mu: baskı senaryosu, kartsız/kartlı A/B, kör hakem)")
    s.add_argument("op", choices=("denetle", "sina"))
    s.add_argument("id", nargs="?", help="sina: ders kimliği (tam ya da kısa)")
    s.add_argument("-n", type=int, default=3, help="sina: koşul başına yanıt sayısı (varsayılan 3)")
    s.add_argument("--to", choices=("claude", "opencode", "agy"), help="sina: denek CLI (varsayılan claude)")
    s.add_argument("--model", help="sina: denek modeli (varsayılan claude için haiku)")
    s.add_argument("--hakem-to", choices=("claude", "opencode", "agy"),
                   help="sina: senaryo yazarı ve hakem CLI (varsayılan claude)")
    s.add_argument("--hakem-model", help="sina: senaryo/hakem modeli (varsayılan claude için sonnet)")
    s.add_argument("--yeniden", action="store_true", help="sina: kayıtlı senaryoyu yeniden üret")
    s.add_argument("--timeout", type=int, default=600)
    s.add_argument("--scope")
    s.add_argument("--session")
    s.add_argument("--no-record", action="store_true", help="sina: episode kaydı ve eşleme güncellemesi yok")
    s.add_argument("--baseline-yaz", action="store_true",
                   help="mevcut kanıtsız+kanıt_kayıp sayısını temel çizgi (.index/ders-baseline.json) olarak kaydet")
    s = p("karar", cmd_karar, "karar: denetle (bayat karar referansları, salt okunur) | sina (öneriyi taze bağlamlı "
                              "salt okunur bir ajana çürüttür; S-113)")
    s.add_argument("op", choices=("denetle", "sina"))
    s.add_argument("--amac", help="sina: kullanıcının asıl amacı ve başarı ölçüsü (kendi dilinde)")
    s.add_argument("--oneri", help="sina: önerilen karar; gerekçeni YAZMA")
    s.add_argument("--kanit", action="append", default=[],
                   help="sina: dayanılan iddia, ölçüldü mü varsayıldı mı ile (tekrarlanabilir)")
    s.add_argument("--to", choices=("claude", "opencode", "agy"),
                   help="sina: çürütücü CLI (varsayılan: prefs.json karar_hakem, yoksa çağıran CLI'nin taze oturumu)")
    s.add_argument("--model", help="sina: çürütücü modeli (claude: sonnet/opus; opencode: sağlayıcı/model)")
    s.add_argument("--timeout", type=int, default=600)
    s.add_argument("--cwd", help="sina: çürütücünün okuyabildiği klasör (kanıt dosyaları buradaysa; varsayılan vault)")
    s.add_argument("--scope")
    s.add_argument("--session")
    s.add_argument("--no-record", action="store_true", help="sina: sonucu hafızaya yazma")
    s = p("gate", cmd_gate, "kapı kararı (ya da --golge: gölge kip özeti)")
    s.add_argument("target", nargs="?")
    s.add_argument("--golge", action="store_true", help="gölge kipteki sınıfların would_block sayıları ve örnekleri")
    s.add_argument("--gun", type=int, default=7, help="--golge: son kaç gün (varsayılan 7)")
    s.add_argument("--axis", default="policy", choices=gate.AXES)
    s = p("is", cmd_is, "cihazdan cihaza iş: ver | liste | goster | calistir | bitir | reddet | izin")
    s.add_argument("op", nargs="?", default="liste",
                   choices=("ver", "liste", "goster", "calistir", "bitir", "reddet", "izin"))
    s.add_argument("hedef", nargs="?", help="ver: hedef cihaz (ad ya da kimlik) · goster/calistir/bitir/reddet: iş kimliği "
                                            "· izin: kapali|onayli|bellek|serbest")
    _is_parser(s)
    s.add_argument("komut", nargs=argparse.REMAINDER, help="ver: `--` sonrası komut (argv; kabuk yok)")
    s = p("cihaz", cmd_cihaz, "çok cihazlı bellek: durum | tanit | liste | ad | cikar | yonetici-ol | mod | ozel")
    s.add_argument("op", nargs="?", default="durum",
                   choices=("durum", "tanit", "liste", "ad", "cikar", "yonetici-ol", "mod", "ozel"))
    s.add_argument("deger", nargs="?", help="ad: yeni ad · cikar: ad ya da kimlik · mod: tek-dal|dalli · ozel: ac|kapat")
    s.add_argument("--ad", help="tanit/ad: cihaz adı (harf/rakam ile başlar; harf, rakam, . _ - ; en çok 32)")
    s.add_argument("--surekli-acik", action="store_true", help="tanit: bu cihaz sürekli açık (yönetici adayı)")
    return ap


def main(argv: list[str] | None = None) -> int:
    _io.utf8_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "hook":
        from .hosts import hook  # BELLEK_KANCA=0 denetimi hook.handle'da: PreToolUse kapısı onunla kapanmaz (G-03)
        return hook.main(argv[1:])
    if argv and argv[0] == "onay":
        from . import onay
        return onay.main(argv[1:])
    if argv and argv[0] in ("mcp-kopru", "mcp-baslik"):
        return _mcp_yardimci(argv[0], argv[1:])
    args = build_parser().parse_args(argv)
    if args.cmd == "task":
        if args.op == "add":
            args.text = args.text_or_id
        elif args.op in ("done", "set"):
            args.id = args.text_or_id
        if args.op != "list" and not args.text_or_id:
            build_parser().error(f"task {args.op}: {'metin' if args.op == 'add' else 'kayıt kimliği'} gerekli")
    if args.cmd == "projects" and args.op == "add" and not args.id:
        build_parser().error("projects add: proje kimliği gerekli")
    try:
        rc = _resolve_short_ids(args)
        if rc is not None:
            return rc
        return args.fn(args)
    except LockBusy:
        print("bellek: yazma kilidi meşgul (exit 75)", file=sys.stderr)
        return EXIT_LOCK
    except KeyError as e:
        print(f"bellek: bulunamadı: {e}", file=sys.stderr)
        return 1
    except BrokenPipeError:  # `bellek export | head`: okuyan erken kapandı; ileti yok, çıkışta yeniden patlamasın
        try:
            devnull = os.open(os.devnull, os.O_WRONLY | _io.O_BINARY)
            os.dup2(devnull, sys.stdout.fileno())
        except (OSError, ValueError):
            pass
        return 141
    except (OSError, ValueError) as e:  # eksik dosya, bozuk JSON/frontmatter, doğrulama hatası: yığın izi değil ileti
        print(f"bellek: {type(e).__name__}: {e}", file=sys.stderr)
        return 1
    except Exception as e:  # noqa: BLE001 — beklenmeyen iç hata (S-100): kaydedilir, ajan çözmeyi dener / kullanıcı bildirir
        try:
            from . import hatarapor
            try:
                root = find_vault(getattr(args, "vault", None))
            except (SystemExit, Exception):  # noqa: BLE001 — vault bulunamadı: kayıtsız, ileti yine basılır
                root = None
            hid = hatarapor.kaydet(root, utcnow(), f"cli/{args.cmd}", e)
            print(f"bellek: beklenmeyen iç hata: {type(e).__name__}: {hatarapor.temizle(str(e), root)[:300]}",
                  file=sys.stderr)
            if hid:
                print(f"bellek: kaydedildi {hid} — ayrıntı `./bellek hata goster {hid}`, bildirmek "
                      f"`./bellek hata bildir {hid}`", file=sys.stderr)
                print(hatarapor.ajan_notu(hid), file=sys.stderr)
        except Exception:  # noqa: BLE001 — kayıt yolu da bozuk: yine yığın izi değil, tek satır
            print(f"bellek: beklenmeyen iç hata: {type(e).__name__}", file=sys.stderr)
        return 70
