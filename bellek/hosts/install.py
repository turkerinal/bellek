"""Host kurulumu.

İki biçim:
- **Gömülü (taşınabilir) vault** — `bellek setup <vault>`: motor `<vault>/.bellek/motor/`
  altına kopyalanır, Claude Code kancası `$CLAUDE_PROJECT_DIR` ile, OpenCode eklentisi kendi
  dosya konumundan vault'u bulur. Codex/Antigravity ortam değişkeni vermediği için kanca,
  çalışma klasöründen yukarı `.bellek-vault` arayan kısa bir önyükleyicidir. Klasör
  taşınsa/klonlansa da hiçbir host için yeniden kurulum gerekmez.
- Genel (küresel) köprü 0.107.0'da kaldırıldı (S-165): bellek yalnız kasa klasöründe açılan CLI'de çalışır;
  güncelleme eski köprü dosyalarındaki bellek girdilerini temizler (`kopru_temizle`).

Kurulum yalnız `bellek` girdilerini ekler/değiştirir; başka kancalara dokunmaz. Var olan dosya
değiştirilmeden önce `.bak.<n>` yedeği alınır (en yeni 3'ü kalır). `--uninstall` yalnız `bellek hook` girdilerini siler.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path

from .. import _io, derleme, vcs
from . import skills_builtin

MARK = " hook --host "  # komutta başlatıcı yolu tırnaklı olabilir; ayırt edici parça bu
REPO = Path(__file__).resolve().parents[2]
LAUNCHER = REPO / "bin" / "bellek"
EDIT_MATCHER = "Edit|Write|MultiEdit|NotebookEdit|apply_patch"
# Claude Code PreToolUse: MCP araçları `mcp__<sunucu>__<araç>` adını taşır. Harf/rakam/`_`/`|` dışında karakter
# içeren matcher regex'tir; `^(...)$` hem çapalı hem çapasız eşleştirmede yalnız bu adları seçer (çapasız
# `Write` `TodoWrite`'ı da tutardı). Ayrım (yazma adı + yol alanı) hook.is_write_tool'dadır. Maliyet: yalnız MCP
# çağrısı başına bir kanca süreci; `.*` her araç çağrısına (Read, Grep, Bash…) aynı maliyeti eklerdi.
# Bash (0.7.2, S-46): kabuk kapısı korumalı yola yazan komutu reddeder; maliyet Bash çağrısı başına bir kanca
# süreci (ölçüm DECISIONS S-46'da).
# PostToolUse dar kalır: MCP düzenlemesinin oturum izine girmemesi yalnız "kayıt yok" hatırlatmasını etkiler.
CLAUDE_PRE_MATCHER = f"^({EDIT_MATCHER}|Bash|mcp__.*)$"
# Codex 0.167 yamayı ayrı araçla değil `tool_name: "Bash"` + `command: "apply_patch <<'EOF' …"` ile
# gönderir (canlı gözlem, 2026-11-13). Bash eşleşmezse kanca hiç çağrılmaz ve notes/ korumasız kalır.
CODEX_EDIT_MATCHER = EDIT_MATCHER + "|Bash"
EMBED_DIR = ".bellek/motor"
HOSTS = ("claude", "codex", "opencode", "agy", "hermes")
HOST_ALIASES = {"antigravity": "agy"}  # 0.36'ya dek tahmine dayalı adaptörün adı
# S-163: desteği kaldırılan hostlar. Eski motorun `update`'i yeni motoru bu adlarla çağırabilir (`--host kiro`):
# ad kabul edilir, atlanır; dosyalarını tazeleme temizler.
KALDIRILAN_HOSTLAR = ("kiro", "pi", "omp")
# agy PreToolUse eşleyicisi: boş = her araç. Kapı kararı `hook.is_write_tool`dadır (adı yazma çağrıştıran + yol taşıyan
# araç, kabuk, MCP); agy'nin araç adları kipe göre değişir (`write_file`/`write_to_file`…) ve MCP araç adı biçimi
# doğrulanmadı: dar bir eşleyici bilinmeyen yazma aracını kapıdan geçirirdi. Maliyet: araç çağrısı başına bir süreç.
AGY_PRE_MATCHER = ""
AGY_POST_MATCHER = "write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content|sed_file|notebook_edit"
AGY_TIMEOUT = 8
DEFAULT_PY = "py -3" if sys.platform == "win32" else "python3"


def _backup(p: Path) -> Path | None:
    """`<ad>.bak.<n>` (n = en büyük + 1); en yeni `host_backup_keep` yedek kalır, eskiler budanır. Yalnız bu
    düzene tam uyan dosyalar silinir (bakim.backup_re). Yedekler `.gitignore`'daki `*.bak.*` ile izlenmez."""
    from .. import bakim
    from .. import constants as C
    if not p.exists():
        return None
    b = bakim.next_backup(p)
    shutil.copy2(p, b)
    bakim.prune_backups(p, C.get("host_backup_keep"))
    return b


def prune_backups(vault: Path) -> list[str]:
    """Birikmiş host dosyası yedeklerini budar (install --refresh, update, doctor --fix-safe)."""
    from .. import bakim
    from .. import constants as C
    return bakim.prune_host_backups(Path(vault), C.get("host_backup_keep"))


def _write(p: Path, text: str, *, backup: bool = False) -> bool:
    """İçerik aynıysa dosyaya DOKUNMAZ (False döner). Neden: çalışan hostlar eklenti/ayar dosyasını
    izler; aynı içeriğin yeniden yazılması bile OpenCode'da eklentiyi yeniden yükletir ve açık
    oturumların hepsine SessionEnd gönderir (canlı gözlem 2026-11-13, `bellek update` sonrası).
    `backup=True` yedeği yalnız içerik gerçekten değişecekse alır; her tazelemede `.bak.N` birikmez."""
    try:
        if p.read_text(encoding="utf-8") == text:
            return False
    except (OSError, UnicodeDecodeError):
        pass
    if backup:
        _backup(p)
    if p.is_symlink():
        p = p.resolve()  # kullanıcının sembolik bağı (dotfiles) düz dosyayla değiştirilmez: hedefe yazılır
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8", newline="")
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)
    return True


def _write_bytes(p: Path, data: bytes) -> bool:
    """İçerik aynıysa dosyaya dokunmaz; değiştiyse atomik olarak ham bayt yazar."""
    try:
        if p.read_bytes() == data:
            return False
    except OSError:
        pass
    if p.is_symlink():
        p = p.resolve()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)
    return True


MOTOR_LAUNCHER = '''#!/usr/bin/env python3
"""bellek başlatıcısı: kurulumsuz çalışır (depo kökünü sys.path'e ekler)."""
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
if sys.argv[1:2] and sys.argv[1] in ("doctor", "install", "setup", "update", "guncelleme", "rollback"):
    # S-191: motoru denetleyen ve yenileyen komutlar derlenmiş kopyaya güvenmez, her modülü kaynaktan derler.
    from importlib.machinery import PathFinder, SourceFileLoader

    class _Kaynaktan(SourceFileLoader):
        def get_code(self, ad):
            yol = self.get_filename(ad)
            return self.source_to_code(self.get_data(yol), yol)

    class _Bulucu:
        @staticmethod
        def find_spec(ad, yol=None, hedef=None):
            spec = PathFinder.find_spec(ad, yol, hedef) if ad.split(".")[0] == "bellek" else None
            if spec is not None and type(spec.loader) is SourceFileLoader:
                spec.loader = _Kaynaktan(spec.loader.name, spec.loader.path)
            return spec

    sys.meta_path.insert(0, _Bulucu)
from bellek.cli import main  # noqa: E402

raise SystemExit(main())
'''


def embed(vault: Path, source: Path | None = None) -> Path:
    """Motoru vault'a kopyalar (yalnız paket + başlatıcı; testler/belgeler değil). Önceki motor
    `.bellek/motor.prev`'e taşınır: `bellek rollback` onu geri getirir."""
    src_repo = Path(source) if source else REPO
    dst = Path(vault) / EMBED_DIR
    prev = Path(vault) / ".bellek" / "motor.prev"
    # Gömülü motorun kendisinden çalıştırılınca kaynak = hedef: yeni kopya yan dizinde kurulduğundan hedef
    # takasa dek yerinde kalır; asıl kaynak (SOURCE) korunur.
    self_copy = dst.exists() and src_repo.resolve() == dst.resolve()
    old_source = None
    if self_copy and (dst / "SOURCE").exists():
        old_source = (dst / "SOURCE").read_text(encoding="utf-8").strip() or None
    # Yeni motor önce yan dizine kurulur, sonra yer değiştirilir: kopya yarıda kesilirse vault motorsuz kalmaz.
    new = Path(vault) / ".bellek" / "motor.new"
    if new.exists():
        _io.rmtree(new)
    build_from = dst if self_copy else src_repo  # özkaynak: hedef henüz yerinde, kopya bitene dek dokunulmaz
    try:
        shutil.copytree(build_from / "bellek", new / "bellek", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        (new / "bin").mkdir(parents=True, exist_ok=True)
        if (build_from / "bin" / "bellek").is_file():
            shutil.copy2(build_from / "bin" / "bellek", new / "bin" / "bellek")
        else:  # `pip install .` (düzenlenemez): bin/ site-packages'a gelmez; başlatıcı buradan yazılır
            (new / "bin" / "bellek").write_text(MOTOR_LAUNCHER, encoding="utf-8", newline="")
            (new / "bin" / "bellek").chmod(0o755)
        for f in ("LICENSE", "README.md"):
            if (build_from / f).exists():
                shutil.copy2(build_from / f, new / f)
        (new / "VERSION").write_text(read_version(build_from) + "\n", encoding="utf-8", newline="")
        source_txt = old_source if self_copy else str(src_repo.resolve())
        (new / "SOURCE").write_text((source_txt or str(dst.resolve())) + "\n", encoding="utf-8", newline="")
        derleme.kur(new)  # S-191: kancalar her açılışta motoru yeniden derlemesin
    except BaseException:
        _io.rmtree(new, ignore_errors=True)
        raise
    if dst.exists():
        if prev.exists():
            _io.rmtree(prev)
        dst.rename(prev)
    new.rename(dst)
    return dst


def read_version(repo: Path) -> str:
    import re as _re
    txt = (Path(repo) / "bellek" / "__init__.py").read_text(encoding="utf-8")
    m = _re.search(r'__version__ = "([^"]+)"', txt)
    if not m:
        raise ValueError(f"sürüm okunamadı: {repo}")
    return m.group(1)


def _refresh_with_motor(vault: Path, hosts: list[str]) -> subprocess.CompletedProcess:
    """Host dosyalarını GÖMÜLÜ motorun şablonlarıyla yeniden yazar (ayrı süreç: çalışan süreç eski koddur).
    Host listesi tazelemeden ÖNCE belirlenir: yarım kalmış bir yazım tanımayı bozup geri dönüşü engellemesin."""
    import subprocess
    motor = vault / EMBED_DIR
    cmd = [sys.executable, str(motor / "bin" / "bellek"), "install", "--refresh", "--vault", str(vault), "--json"]
    for h in hosts:
        cmd += ["--host", h]
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)


def update(vault: Path, source: Path | None = None, check_only: bool = False) -> dict:
    """Gömülü motoru kaynaktan yeniler, kurulu host dosyalarını yeni motorla tazeler.

    Duman testi ya da host tazeleme başarısızsa motor geri alınır ve host dosyaları eski motorla
    yeniden yazılır; böylece motor ile eklentiler hiçbir zaman farklı sürümlerde kalmaz."""
    import subprocess
    vault = Path(vault).resolve()
    motor = vault / EMBED_DIR
    cur = (motor / "VERSION").read_text(encoding="utf-8").strip() if (motor / "VERSION").exists() else "?"
    src = Path(source) if source else Path((motor / "SOURCE").read_text(encoding="utf-8").strip()) if (motor / "SOURCE").exists() else REPO
    new = read_version(src)
    info = {"current": cur, "available": new, "source": str(src)}
    if check_only:
        return {**info, "status": "up_to_date" if cur == new else "available"}
    embed(vault, src)
    try:
        smoke = subprocess.run([sys.executable, str(motor / "bin" / "bellek"), "hook", "--host", "claude", "--vault", str(vault)],
                               input='{"hook_event_name":"SessionStart","session_id":"guncelleme-duman"}',
                               capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    except subprocess.TimeoutExpired:
        rollback(vault)
        return {**info, "status": "rolled_back", "error": "duman testi zaman aşımı (60 sn)"}
    ok = smoke.returncode == 0 and "additionalContext" in smoke.stdout
    if not ok:
        rollback(vault)
        return {**info, "status": "rolled_back", "error": (smoke.stderr or smoke.stdout)[-400:]}
    hosts = installed_hosts(vault)
    try:
        ref = _refresh_with_motor(vault, hosts)
    except subprocess.TimeoutExpired:
        ref = None
    if ref is None or ref.returncode != 0:
        rollback(vault)
        try:
            _refresh_with_motor(vault, hosts)  # eski motorun şablonlarına dön
        except subprocess.TimeoutExpired:
            pass
        why = "zaman aşımı (120 sn)" if ref is None else (ref.stderr or ref.stdout)[-400:]
        return {**info, "status": "rolled_back", "error": "host tazeleme: " + why}
    try:
        files = json.loads((ref.stdout or "[]").strip().splitlines()[-1])
    except (ValueError, IndexError):
        files = []
    return {**info, "status": "updated", "refreshed": files}


def installed_hosts(vault: Path) -> list[str]:
    """Vault'ta taşınabilir (gömülü motorlu) kurulu hostlar. Mutlak yollu kurulumlar ve kurulmamış
    hostlar tazelenmez: güncelleme yeni host kurmaz, kullanıcının kurulum kararını değiştirmez."""
    vault = Path(vault).resolve()

    def has(rel: str, *marks: str) -> bool:
        p = vault / rel
        if not p.is_file():
            return False
        if not marks:
            return True
        txt = p.read_text(encoding="utf-8", errors="replace")
        return any(m in txt for m in marks)

    found = []
    checks = {
        "claude": (".claude/settings.json", EMBED_DIR),
        "codex": (".codex/hooks.json", EMBED_DIR, PORTABLE_MARK),
        "opencode": (".opencode/plugins/bellek.js", EMBED_DIR),
        "hermes": (".hermes/plugins/bellek/__init__.py",),
        "agy": (".agents/hooks.json", EMBED_DIR, PORTABLE_MARK),
    }
    for host in HOSTS:
        rel, *marks = checks[host]
        if has(rel, *marks):
            found.append(host)
    return found


def installed_python(vault: Path) -> str | None:
    """Kurulumda seçilmiş yorumlayıcı (setup --python); varsayılansa None."""
    p = Path(vault) / ".claude" / "settings.json"
    try:
        txt = p.read_text(encoding="utf-8")
    except OSError:
        return None
    import re as _re
    m = _re.search(r'"command":\s*"([^"\\]*(?:\\.[^"\\]*)*?)\s+\\"\$CLAUDE_PROJECT_DIR/' + _re.escape(EMBED_DIR), txt)
    py = m.group(1).replace('\\"', '"').strip() if m else None
    return None if not py or py == DEFAULT_PY else py


def refresh_hosts(vault: Path, hosts: list[str] | None = None) -> list[str]:
    """Kurulu taşınabilir hostların (ya da verilenlerin) dosyalarını ve skill'leri çalışan motorun
    şablonlarıyla yeniden yazar."""
    vault = Path(vault).resolve()
    py = installed_python(vault)

    def stamp(p: str):
        try:
            return Path(p).stat().st_mtime_ns
        except OSError:
            return None

    targets: list[str] = []
    before: dict[str, int | None] = {}
    # Eski motor `update` sırasında kurulu hostu eski adıyla (`antigravity`) verir: yeni adına çevrilir, yinelenmez.
    names = [HOST_ALIASES.get(h, h) for h in (installed_hosts(vault) if hosts is None else hosts)
             if h not in KALDIRILAN_HOSTLAR]
    for h in dict.fromkeys(names):
        # install aynı içeriği yazmaz; neyin değiştiği yazımdan önceki/sonraki mtime'dan anlaşılır.
        for p in _host_paths(h, vault):
            before.setdefault(p, stamp(p))
        targets += install(h, vault, portable=True, python=py)
    if any((vault / d).is_dir() for d in skills_builtin.SKILL_DIRS):
        for d in skills_builtin.SKILL_DIRS:
            for name in (*skills_builtin.SKILLS, *skills_builtin.KALDIRILAN):
                p = str(vault / d / name / "SKILL.md")
                before.setdefault(p, stamp(p))
        targets += install_skills(vault)
    targets += _kaldirilan_host_dosyalari(vault)
    if (vault / EMBED_DIR / "bellek").is_dir():  # 0.133.6 ve öncesinden güncellemede motoru eski `embed` kopyalar
        derleme.kur(vault / EMBED_DIR)
    if os.environ.get("BELLEK_KOPRU_TEMIZLE") != "0":  # testler gerçek HOME'a dokunmasın
        targets += kopru_temizle()
    prune_backups(vault)  # önceki sürümlerin biriktirdiği `.bak.N` (raporlanmaz: host dosyası değişmedi)
    from .. import vault as V
    agents = [str(vault / "AGENTS.md")] if V.ensure_agents(vault) else []  # 0.7.4'e kadar güncellemede yenilenmiyordu
    # Vault kökü başlatıcısı 0.55.0'a kadar güncellemede yenilenmiyordu (Git Bash `py -3` düzeltmesi ulaşmazdı).
    # Yalnız bizim yazdığımız başlatıcı yenilenir: kullanıcının kendi `bellek` dosyasına ve olmayana dokunulmaz.
    lp = vault / "bellek"
    try:
        ours = lp.is_file() and lp.read_text(encoding="utf-8").startswith(_LAUNCHER_MARK)
    except (OSError, UnicodeDecodeError):
        ours = False
    if ours:
        targets.append(str(lp))
        before.setdefault(str(lp), stamp(str(lp)))
        write_root_launcher(vault, python=py, portable=True)
        if sys.platform == "win32":
            cmd = str(vault / "bellek.cmd")
            before.setdefault(cmd, stamp(cmd))
            targets.append(cmd)
    # Yalnız gerçekten değişen (ya da yeni) dosyalar raporlanır.
    return [p for p in dict.fromkeys(targets) if stamp(p) != before.get(p)] + agents


def _host_paths(host: str, vault: Path) -> list[str]:
    # Tek kaynak vcs.HOST_FILES: tur sonu kurcalama denetimi de aynı listeyi izler.
    from .. import vcs
    host = HOST_ALIASES.get(host, host)
    rel = ([".hermes/plugins/bellek"] if host == "hermes" else []) + list(vcs.HOST_FILES[host])
    return [str(Path(vault).resolve() / r) for r in rel]


def rollback(vault: Path) -> dict:
    vault = Path(vault).resolve()
    motor, prev = vault / EMBED_DIR, vault / ".bellek" / "motor.prev"
    if not prev.exists():
        raise FileNotFoundError("geri alınacak önceki motor yok (.bellek/motor.prev)")
    bad = vault / ".bellek" / "motor.bad"
    if bad.exists():
        _io.rmtree(bad)
    if motor.exists():
        motor.rename(bad)
    prev.rename(motor)
    derleme.kur(motor)  # `motor.prev` git'te izlenmez: eski kopyalara güvenilmez, kaynaktan yenilenir
    return {"status": "rolled_back", "version": (motor / "VERSION").read_text(encoding="utf-8").strip()}


PORTABLE_MARK = "'hook','--host'"  # taşınabilir önyükleyici komutunu tanıtan parça


def _bootstrap(host: str, py: str) -> str:
    """Ortam değişkeni vermeyen hostlar için taşınabilir komut: çalışma klasöründen yukarı doğru
    `.bellek-vault` + gömülü motor arar. Vault yoksa sessizce çıkar (fail-open). BELLEK_KANCA=0 burada denetlenmez: motor bağlam kancalarını susturur, PreToolUse kapısını değil (G-03). Mutlak yol yok."""
    code = ("import os,sys;"
            "from pathlib import Path as P;c=P.cwd().resolve();"
            "v=next((d for d in (c,*c.parents) if (d/'.bellek-vault').is_file() "
            f"and (d/'{EMBED_DIR}/bin/bellek').is_file()),None);v or sys.exit(0);"
            f"sys.dont_write_bytecode=True;sys.path.insert(0,str(v/'{EMBED_DIR}'));"
            f"from bellek.cli import main;sys.exit(main([{PORTABLE_MARK},'{host}','--vault',str(v)]+sys.argv[1:]))")
    return f'{py} -c "{code}"'


def _quote_py(py: str) -> str:
    """Boşluklu yorumlayıcı YOLUNU tırnaklar (`C:\\Program Files\\...\\python.exe` tırnaksız bölünür). `py -3` gibi
    çok sözcüklü önek yol değildir, dokunulmaz; boşluksuz yol da değişmez (Linux komutları bayt bayt aynı)."""
    if py.startswith('"') or not any(ch.isspace() for ch in py) or not ("/" in py or "\\" in py):
        return py
    return f'"{py}"'


def _cmd(host: str, vault: Path, portable: bool, python: str | None = None) -> str:
    py = _quote_py(python or (DEFAULT_PY if portable else sys.executable))
    if portable and host == "claude":
        return f'{py} "$CLAUDE_PROJECT_DIR/{EMBED_DIR}/bin/bellek" hook --host claude --vault "$CLAUDE_PROJECT_DIR"'
    if portable and host in ("codex", "agy"):
        return _bootstrap(host, py)
    launcher = (Path(vault) / EMBED_DIR / "bin" / "bellek") if portable else LAUNCHER
    return f'{py} "{launcher}" hook --host {host} --vault "{vault}"'


def _hooks_block(host: str, vault: Path, portable: bool, python: str | None = None) -> dict:
    c = _cmd(host, vault, portable, python)
    h = lambda t=5: [{"type": "command", "command": c, "timeout": t}]  # noqa: E731
    m = CODEX_EDIT_MATCHER if host == "codex" else EDIT_MATCHER
    pre = CLAUDE_PRE_MATCHER if host == "claude" else m
    return {
        "SessionStart": [{"hooks": h()}],
        "UserPromptSubmit": [{"hooks": h()}],
        "PreToolUse": [{"matcher": pre, "hooks": h()}],
        "PostToolUse": [{"matcher": m, "hooks": h()}],
        "PreCompact": [{"hooks": h()}],
        "Stop": [{"hooks": h()}],
        "SessionEnd": [{"hooks": h(3)}],  # Codex SessionEnd'i 3 sn'ye kırpar (canlı gözlem)
    }


def _ours(cmd: str) -> bool:
    return "bellek" in cmd and (MARK in cmd or PORTABLE_MARK in cmd)


def _strip_ours(hooks: dict) -> dict:
    out = {}
    for ev, groups in (hooks or {}).items():
        kept = []
        for g in groups if isinstance(groups, list) else []:
            if not isinstance(g, dict):
                continue
            hs = [x for x in g.get("hooks", []) if not (isinstance(x, dict) and _ours(str(x.get("command", ""))))]
            if hs:
                kept.append({**g, "hooks": hs})
        if kept:
            out[ev] = kept
    return out


CLAUDE_ALLOW = ["Bash(./bellek:*)", "Bash(./bellek *)", "Bash(python3 .bellek/motor/bin/bellek:*)",
                "Bash(python3 .bellek/motor/bin/bellek *)"]
_LAUNCHER_MARK = "#!/bin/sh\n# bellek kısayolu:"
ROOT_LAUNCHER = vcs.ROOT_LAUNCHER


def _cmd_py(python: str | None = None, *, portable: bool = True) -> str:
    """Windows `bellek.cmd` yorumlayıcı öneki (kanca komutu `_cmd` ile aynı seçim)."""
    py = python or ("py -3" if portable else sys.executable)
    if py.startswith('"') and py.endswith('"'):
        return py
    if "/" in py or "\\" in py or os.sep in py:
        return f'"{py}"'
    return py


def _oem_codepage() -> str:
    """cmd.exe'nin toplu iş dosyasını çözdüğü kod sayfası (varsayılan konsol: OEM; Türkçe Windows'ta cp857)."""
    try:
        import ctypes
        return f"cp{ctypes.windll.kernel32.GetOEMCP()}"  # type: ignore[attr-defined]
    except (AttributeError, OSError):
        return "ascii"


def _windows_launcher_bytes(python: str | None = None, *, portable: bool = True) -> bytes:
    """Windows vault kökü başlatıcısı (`bellek.cmd`, CRLF satır sonlu ham baytlar). Toplu iş dosyasında `%`
    açılımdır (`%%` yazılır); cmd.exe baytları OEM kod sayfasıyla çözer, ASCII dışı yol o kod sayfasında yazılır."""
    py = _cmd_py(python, portable=portable).replace("%", "%%")
    text = f'@echo off\r\n{py} "%~dp0.bellek\\motor\\bin\\bellek" %*\r\n'
    if text.isascii():
        return text.encode("ascii")
    cp = _oem_codepage()
    try:
        return text.encode(cp)
    except (UnicodeEncodeError, LookupError):
        raise ValueError(f"bellek.cmd: yorumlayıcı yolu {py!r} konsolun kod sayfasında ({cp}) yazılamıyor; ASCII bir "
                         "yol ya da `--python \"py -3\"` kullanın") from None


def write_root_launcher(vault: Path, *, python: str | None = None, portable: bool = True) -> list[str]:
    """Vault kökü başlatıcısını (`bellek`; Windows'ta ayrıca `bellek.cmd`) yazar."""
    vault = Path(vault)
    lp = vault / "bellek"
    if not lp.exists() or lp.read_text(encoding="utf-8") != ROOT_LAUNCHER:
        _write(lp, ROOT_LAUNCHER)
        lp.chmod(0o755)
    written = [str(lp)]
    if sys.platform == "win32":
        cmd_lp = vault / "bellek.cmd"
        _write_bytes(cmd_lp, _windows_launcher_bytes(python=python, portable=portable))
        written.append(str(cmd_lp))
    return written


def _load_json(path: Path) -> dict:
    """Var olan kullanıcı yapılandırması; bozuksa (yorum, sondaki virgül) açık iletiyle durur, dosyaya dokunulmaz."""
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as e:
        raise ValueError(f"{path} geçerli JSON değil ({e}); dosyaya dokunulmadı, elle düzeltin") from None
    if not isinstance(data, dict):
        raise ValueError(f"{path} bir JSON nesnesi değil; dosyaya dokunulmadı")
    return data


def _merge_settings(path: Path, host: str, vault: Path, uninstall: bool, portable: bool,
                    python: str | None = None) -> str:
    if uninstall and not path.exists():
        return str(path)  # D-6: kaldırma olmayan dosyayı yaratmaz
    data = _load_json(path)
    hooks = _strip_ours(data.get("hooks") if isinstance(data.get("hooks"), dict) else {})
    if not uninstall:
        for ev, groups in _hooks_block(host, vault, portable, python).items():
            hooks.setdefault(ev, []).extend(groups)
    if hooks:
        data["hooks"] = hooks
    else:
        data.pop("hooks", None)
    if host == "claude" and portable:
        # Hafıza komutları onay istemesin (yazma kendi kapılarından geçer); yerleşik
        # auto-memory kapanır ki kalıcı hafıza tek yerde (bellek) olsun.
        if not isinstance(data.get("permissions"), dict):
            data["permissions"] = {}
        perms = data["permissions"]
        # Yalnız bizim eklediğimiz kurallar çıkarılır: kullanıcının "bellek" geçen kendi kuralları kalır.
        allow = [x for x in (perms.get("allow") if isinstance(perms.get("allow"), list) else []) if x not in CLAUDE_ALLOW]
        if not uninstall:
            allow += CLAUDE_ALLOW
        if allow:
            perms["allow"] = allow
        else:
            perms.pop("allow", None)
        if not perms:
            data.pop("permissions")
        if uninstall:
            data.pop("autoMemoryEnabled", None)
        else:
            data["autoMemoryEnabled"] = False
    _write(path, json.dumps(data, ensure_ascii=False, indent=2) + "\n", backup=True)
    return str(path)


def _opencode_plugin(vault: Path | None, portable: bool, python: str | None = None) -> str:
    src = (Path(__file__).parent / "opencode_plugin.js").read_text(encoding="utf-8")
    esc = lambda s: str(s).replace("\\", "\\\\")  # noqa: E731
    if portable:
        # Vault, eklentinin kendi konumundan türetilir: <vault>/.opencode/plugins/bellek.js
        src = src.replace('const PYTHON = process.env.BELLEK_PYTHON || "__PYTHON__"',
                          f'const PYTHON = process.env.BELLEK_PYTHON || {json.dumps((python or DEFAULT_PY).split()[0])}')
        src = src.replace('import { execFile } from "node:child_process"',
                          'import { execFile } from "node:child_process"\nimport { dirname, join } from "node:path"\n'
                          'import { fileURLToPath } from "node:url"\n'
                          'const HERE_VAULT = dirname(dirname(dirname(fileURLToPath(import.meta.url))))')
        src = src.replace('const LAUNCHER = "__LAUNCHER__"', f'const LAUNCHER = join(HERE_VAULT, "{EMBED_DIR}", "bin", "bellek")')
        src = src.replace('const VAULT = process.env.BELLEK_VAULT || "__VAULT__"', "const VAULT = process.env.BELLEK_VAULT || HERE_VAULT")
        return src
    return (src.replace("__PYTHON__", esc(sys.executable)).replace("__LAUNCHER__", esc(LAUNCHER))
               .replace("__VAULT__", esc(vault)))


_FEAT_HDR = re.compile(r"^[ \t]*\[features\][ \t]*(#.*)?$", re.M)
_FEAT_HOOKS = re.compile(r"^[ \t]*hooks[ \t]*=[ \t]*true\b", re.M)


def _insert_top(txt: str, hdr, line: str) -> str:
    """Üst düzeye (ilk tablo başlığından önce) bir satır ekler."""
    if not hdr:
        return txt.rstrip("\n") + "\n" + line
    return txt[:hdr.start()].rstrip("\n") + "\n" + line + "\n" + txt[hdr.start():]


def codex_kurallari(vault: Path) -> str:
    """`.codex/rules/bellek.rules`: Codex'in komut kuralı (execpolicy). Yalnız salt okunur devir (`bellek devret --mode
    oku …`) korumalı alanın dışında sorusuz çalışır: devredilen CLI ağ ve kendi ev dizini ister, Codex korumalı alanında
    ikisi de kapalıdır (canlı ölçüm 2026-12-19: devir 120 sn zaman aşımı). `--mode yaz` kurala uymaz, Codex'in olağan
    kuralında kalır (korumalı alan ya da kullanıcı onayı): Codex modeli kendi korumalı alanını öteki CLI'ye yazma işi
    vererek aşamaz. Öteki bellek komutları da olağan kuralda; bellek kapısı (PreToolUse) devret komutunu da görür."""
    yol = json.dumps(str(vault / "bellek"), ensure_ascii=False)
    return ("# bellek tarafından yazılır (bellek install/update); elle düzenlemeyin, yeniden yazılır.\n"
            "# Yalnız CLI'lar arası devir korumalı alanın dışında çalışır (öteki CLI ağ ve kendi ev dizini ister).\n"
            "# Yalnız kasanın mutlak yolu: göreli `./bellek` her klasördeki aynı adlı betiğe uyardı.\n"
            f'prefix_rule(pattern = [{yol}, "devret", "--mode", "oku"], decision = "allow")\n')


def _codex_features(txt: str) -> str:
    """config.toml'da `[features] hooks = true` sağlar. Var olan `[features]` tablosuna satır eklenir (ikinci tablo
    açmak geçersiz TOML olurdu); `hooks` zaten açıksa metin değişmez; `hooks = false` kullanıcı kararıdır, yine de
    açılır (kanca çalışsın diye) ve satır yerinde değiştirilir."""
    first_hdr = re.search(r"^[ \t]*\[", txt, re.M)
    top = txt[:first_hdr.start()] if first_hdr else txt  # tablo başlığından önceki üst düzey anahtarlar
    dotted = re.search(r"^([ \t]*features[ \t]*\.[ \t]*hooks[ \t]*=[ \t]*)(\S[^\n#]*?)([ \t]*(?:#.*)?)$", top, re.M)
    if dotted:
        if dotted.group(2) == "true":
            return txt
        return txt[:dotted.start()] + dotted.group(1) + "true" + dotted.group(3) + txt[dotted.end():]
    inline = re.search(r"^([ \t]*features[ \t]*=[ \t]*)\{([^}\n]*)\}", top, re.M)
    if inline:
        body = inline.group(2)
        if re.search(r"(?<![\w-])hooks[ \t]*=[ \t]*true\b", body):
            return txt
        if re.search(r"(?<![\w-])hooks[ \t]*=", body):
            body = re.sub(r"((?<![\w-])hooks[ \t]*=[ \t]*)[^,}]*?([ \t]*(?:,|$))", r"\1true\2", body, count=1)
        else:
            body = " hooks = true," + body if body.strip() else " hooks = true "
        return txt[:inline.start(2)] + body + txt[inline.end(2):]
    if re.search(r"^[ \t]*features[ \t]*\.", top, re.M):
        # başka noktalı `features.*` anahtarları var: `[features]` açmak ikinci bildirim olurdu
        return _insert_top(txt, first_hdr, "features.hooks = true\n")
    m = _FEAT_HDR.search(txt)
    if not m:
        return txt.rstrip("\n") + ("\n\n" if txt else "") + "[features]\nhooks = true\n"
    nxt = re.search(r"^[ \t]*\[", txt[m.end():], re.M)
    end = m.end() + nxt.start() if nxt else len(txt)
    body = txt[m.end():end]
    if _FEAT_HOOKS.search(body):
        return txt
    if re.search(r"^[ \t]*hooks[ \t]*=", body, re.M):
        body = re.sub(r"^([ \t]*)hooks[ \t]*=.*$", r"\1hooks = true", body, count=1, flags=re.M)
        return txt[:m.end()] + body + txt[end:]
    return txt[:m.end()] + "\nhooks = true" + (body if body.startswith("\n") else "\n" + body) + txt[end:]


HERMES_YAML = """name: bellek
version: 1.0.0
description: bellek kaynaklı hafıza (her tur bağlam, oturum sonu kaydı).
provides_hooks:
  - pre_llm_call
  - on_session_finalize
"""


def install(host: str, vault: Path, *, uninstall: bool = False,
            portable: bool = False, python: str | None = None) -> list[str]:
    vault = Path(vault).resolve()
    host = HOST_ALIASES.get(host, host)
    done: list[str] = []
    if host == "claude":
        target = vault / ".claude" / ("settings.json" if portable else "settings.local.json")
        done.append(_merge_settings(target, host, vault, uninstall, portable, python))
    elif host == "hermes":
        d = vault / ".hermes" / "plugins" / "bellek"
        if uninstall:
            if d.exists():
                _io.rmtree(d)
        else:
            _write(d / "__init__.py", (Path(__file__).parent / "hermes_plugin.py").read_text(encoding="utf-8"))
            _write(d / "plugin.yaml", HERMES_YAML)
        # Hermes'in kendi eklenti klasörüne (~/.hermes/plugins) bağlamak kullanıcı kararıdır:
        # çalışan bir geçide eklenti eklemek dışarıya dönük bir değişikliktir.
        done.append(str(d))
    elif host == "codex":
        base = vault / ".codex"
        done.append(_merge_settings(base / "hooks.json", host, vault, uninstall, portable, python))
        cfg = base / "config.toml"
        txt = cfg.read_text(encoding="utf-8") if cfg.exists() else ""
        rules = base / "rules" / "bellek.rules"
        if uninstall:
            if rules.exists():
                rules.unlink()
        else:
            new_txt = _codex_features(txt)
            if new_txt != txt:
                _backup(cfg)
                _write(cfg, new_txt)
                done.append(str(cfg))
            kural = codex_kurallari(vault)
            if not rules.exists() or rules.read_text(encoding="utf-8") != kural:
                _write(rules, kural)
                done.append(str(rules))
    elif host == "opencode":
        p = vault / ".opencode" / "plugins" / "bellek.js"
        if uninstall:
            if p.exists():
                p.unlink()
        else:
            _write(p, _opencode_plugin(vault, portable, python))
        done.append(str(p))
    elif host == "agy":
        # agy 1.5.14 CANLI doğrulandı (DECISIONS S-90): iş alanı `.agents/hooks.json` (vault içi, taşınabilir).
        p = vault / ".agents" / "hooks.json"
        if uninstall and not p.exists():
            return [str(p)]
        data = _load_json(p)
        data.pop("bellek", None)
        if not uninstall:
            c = _cmd("agy", vault, portable, python)
            h = lambda ev: {"type": "command", "command": f"{c} --event {ev}", "timeout": AGY_TIMEOUT}  # noqa: E731
            data["bellek"] = {"SessionStart": [h("SessionStart")], "PreInvocation": [h("PreInvocation")],
                              "PreToolUse": [{"matcher": AGY_PRE_MATCHER, "hooks": [h("PreToolUse")]}],
                              "PostToolUse": [{"matcher": AGY_POST_MATCHER, "hooks": [h("PostToolUse")]}],
                              "Stop": [h("Stop")]}
        if uninstall and not data:
            _backup(p)
            p.unlink()  # yalnız bizim girdimiz vardı: boş dosya bırakılmaz
        else:
            _write(p, json.dumps(data, ensure_ascii=False, indent=2) + "\n", backup=True)
        done.append(str(p))
    else:
        raise ValueError(f"bilinmeyen host: {host}")
    return done


def kopru_dosyalari(home: Path | None = None) -> dict[str, Path]:
    """0.106 ve öncesinin kurduğu genel köprü dosyaları (S-165'te kaldırıldı)."""
    from .. import eskikopru
    return eskikopru.dosyalar(home)


def kopru_temizle(home: Path | None = None) -> list[str]:
    """Eski genel köprü dosyalarından YALNIZ bellek girdilerini çıkarır (S-165): kullanıcının kendi ayarları,
    izinleri ve kancaları kalır; değişen paylaşılan dosyanın `.bak` yedeği alınır. Bozuk JSON'a dokunulmaz."""
    done: list[str] = []
    for host, p in kopru_dosyalari(home).items():
        try:
            if not p.is_file():
                continue
            if host == "opencode":
                if p.read_text(encoding="utf-8", errors="replace").startswith("// bellek OpenCode eklentisi"):
                    p.unlink()
                    done.append(str(p))
                continue
            data = _load_json(p)
            if host == "agy":
                if "bellek" not in data:
                    continue
                data.pop("bellek")
            else:
                old = data.get("hooks") if isinstance(data.get("hooks"), dict) else {}
                new = _strip_ours(old)
                if new == old:
                    continue
                if new:
                    data["hooks"] = new
                else:
                    data.pop("hooks", None)
            if data:
                _write(p, json.dumps(data, ensure_ascii=False, indent=2) + "\n", backup=True)
            else:
                _backup(p)
                p.unlink()
            done.append(str(p))
        except (OSError, ValueError) as e:
            print(f"bellek: eski genel köprü temizlenemedi ({p}): {e}", file=sys.stderr)
    return done


def install_skills(vault: Path) -> list[str]:
    out = []
    for d in skills_builtin.SKILL_DIRS:
        for name, text in skills_builtin.SKILLS.items():
            p = Path(vault) / d / name / "SKILL.md"
            _write(p, text)
            out.append(str(p))
        for name in skills_builtin.KALDIRILAN:
            out += _bizimse_sil(Path(vault) / d / name / "SKILL.md", skills_builtin.MARKER)
    for d in skills_builtin.KALDIRILAN_DIRS:
        for name in (*skills_builtin.SKILLS, *skills_builtin.KALDIRILAN):
            out += _bizimse_sil(Path(vault) / d / name / "SKILL.md", skills_builtin.MARKER)
    return out


def _bizimse_sil(p: Path, isaret: str) -> list[str]:
    """Dosya bellek'in yazdığı kopyaysa (içinde `isaret` varsa) siler, boşalan klasörleri kaldırır. Değilse dokunmaz."""
    try:
        if p.is_symlink() or isaret not in p.read_text(encoding="utf-8"):
            return []
        p.unlink()
    except (OSError, UnicodeDecodeError):  # yok ya da okunamıyor: dokunma
        return []
    for d in (p.parent, p.parent.parent, p.parent.parent.parent):  # `.omp/hooks/pre/bellek.ts` üç kat derin
        if d.name.startswith(".") and d.parent.name.startswith("."):
            break  # gizli kök klasörün üstüne çıkma
        try:
            d.rmdir()
        except OSError:  # klasörde başka dosya var
            break
        if d.name.startswith("."):
            break  # `.omp`, `.pi`, `.kiro` gibi host kökü silindi; vault köküne dokunma
    return [str(p)]


# S-163: desteği kaldırılan hostların (Kiro, Pi, OMP) bellek'in yazdığı kanca dosyaları; içerik işaretiyle tanınır.
_KALDIRILAN_HOSTLAR = ((".kiro/hooks/bellek.json", "bellek SessionStart"),
                       (".pi/extensions/bellek.ts", "// bellek eklentisi"),
                       (".omp/hooks/pre/bellek.ts", "// bellek eklentisi"))


def _kaldirilan_host_dosyalari(vault: Path) -> list[str]:
    out: list[str] = []
    for rel, isaret in _KALDIRILAN_HOSTLAR:
        out += _bizimse_sil(Path(vault) / rel, isaret)
    return out


from ..companion import COMPANION  # noqa: E402  (başlangıç şablonları çekirdekte)


def setup(vault: Path, hosts: tuple[str, ...] = HOSTS, python: str | None = None,
          dil: str | None = None, dil_adi: str | None = None) -> list[str]:
    """Taşınabilir vault: motoru göm, kancaları kur, skill'leri yaz, yönergeleri ekle.
    `dil` verilirse boş `pinned/` o dilin şablonlarıyla ve Core.md'de dil satırıyla doldurulur."""
    from .. import vault as V
    from ..companion import companion_for
    vault = Path(vault).resolve()
    V.init_vault(vault)
    done = [str(embed(vault))]
    for h in hosts:
        done += install(h, vault, portable=True, python=python)
    done += write_root_launcher(vault, python=python, portable=True)
    pin = vault / "pinned"
    if not pin.exists() or not any(pin.glob("*.md")):
        for name, text in companion_for(dil, dil_adi).items():
            _write(pin / name, text)
            done.append(str(pin / name))
    done += install_skills(vault)
    gem = vault / "GEMINI.md"
    if not gem.exists():
        gem.write_text("@AGENTS.md\n", encoding="utf-8", newline="")
    gi = vault / ".gitignore"
    txt = gi.read_text(encoding="utf-8") if gi.exists() else ""
    for line in (".index/", ".locks/", "__pycache__/", "*.bak.*"):
        if line not in txt.split("\n"):
            txt += ("" if txt.endswith("\n") or not txt else "\n") + line + "\n"
    gi.write_text(txt, encoding="utf-8", newline="")
    return done
