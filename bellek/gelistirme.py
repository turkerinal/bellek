"""Geliştirme modu (S-96): ajan bir git projesinde kod düzenlemeye başlayınca kendiliğinden açılır.

İki parça, ikisi de deterministik (model çağrısı yok):
1. Protokol: oturumda bir depodaki İLK kod düzenlemesinde, o tura bir kez kısa bir geliştirme protokolü ve
   (depo kayıtlı bir projeyse ve oturumun kapsamı başkaysa) o projenin kural/tercih kayıtları girer. Oturum
   vault'ta açılıp başka klasördeki projeyi düzenlerken proje kuralları kartta hiç görünmüyordu.
2. Test kapısı: kod değişti ama değişiklikten sonra test komutu çalışmadıysa tur sonunda BİR KEZ hatırlatır
   (bir test çalışana dek tekrar etmez). Tetikleyici olaydır (düzenleme/komut sırası), kural metni değil.

Kaynak: obra/superpowers'taki verification-before-completion ve TDD becerilerinden uyarlandı; beceri yükleme
zorunluluğu ve her oturuma giriş metni alınmadı (token maliyeti, kullanıcının kendi kurallarıyla çakışma).
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from . import gate, projects, schema

# Kod dosyası uzantıları: belge/ayar düzenlemesi geliştirme modunu açmaz, test kapısını kirletmez.
CODE_EXT = frozenset({
    ".py", ".pyi", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".go", ".rs", ".c", ".h", ".cc", ".cpp", ".cxx",
    ".hpp", ".hh", ".java", ".kt", ".kts", ".scala", ".swift", ".m", ".mm", ".cs", ".fs", ".rb", ".php", ".lua",
    ".pl", ".r", ".jl", ".dart", ".ex", ".exs", ".erl", ".hs", ".ml", ".zig", ".nim", ".sh", ".bash", ".zsh",
    ".fish", ".ps1", ".sql", ".vue", ".svelte", ".cu", ".f90", ".ipynb",
})

# Test çalıştırıcıları. Bu kalıbın KAYNAK METNİ OpenCode eklentisinde de birebir bulunur (eklenti yalnız eşleşen
# kabuk komutunu kancaya yollar); `tests/test_gelistirme.py` iki kopyanın eşitliğini denetler.
TEST_RE_SRC = (r"(?:^|[\s;&|(/])(?:pytest|py\.test|tox|nox|jest|vitest|mocha|ava|rspec|phpunit|ctest|"
               r"unittest|nextest|cargo\s+test|go\s+test|deno\s+test|bun\s+test|swift\s+test|dotnet\s+test|"
               r"mvn\s+(?:-\S+\s+)*(?:test|verify)|gradlew?\s+(?:\S+\s+)*test|(?:npm|pnpm|yarn)\s+(?:run\s+)?test|"
               r"make\s+(?:\S+\s+)*(?:test|check)|[\w./-]*tests?\.sh)(?=$|[\s;&|):])")
TEST_RE = re.compile(TEST_RE_SRC)

PROJECT_RULES_CHARS = 1500  # proje kuralları bloğunun tavanı (tur bağlamı; kart bütçesinden ayrı)

PROTOCOL = (
    "bellek development mode: you started changing code in the git repository {repo}. Until the work is done:\n"
    "- Bug fix: first add a test that FAILS on the current code, then fix, then see it pass.\n"
    "- Before saying it works, is fixed or passes: run the verification (tests, build) in THIS turn and quote the "
    "result. An earlier run, \"should work\" or a subagent's success report is not evidence; check the diff.\n"
    "- If a check fails or you could not run it, say so plainly with the output.\n"
    "- Commit after each meaningful step that passes its checks."
)


def is_code(path: str) -> bool:
    return Path(str(path)).suffix.lower() in CODE_EXT


def is_test_command(cmd) -> bool:
    return isinstance(cmd, str) and bool(TEST_RE.search(cmd))


def repo_root(vault: Path, path: str, cwd: str | None = None) -> Path | None:
    """Düzenlenen dosyanın git deposu kökü; vault içindeyse ya da depo yoksa None. Göreli yol `cwd`'ye göredir."""
    p = Path(str(path)).expanduser()
    if not p.is_absolute():
        p = Path(cwd or vault) / p
    try:
        p = p.resolve()
    except OSError:
        return None
    if gate.inside_vault(Path(vault), str(p)):
        return None
    for d in [p, *p.parents] if p.is_dir() else p.parents:
        if (d / ".git").exists():
            return d
    return None


def code_repo(vault: Path, path: str, cwd: str | None = None) -> Path | None:
    """Kod dosyasıysa ve vault dışı bir git deposundaysa deponun kökü."""
    return repo_root(vault, path, cwd) if is_code(path) else None


def enabled(vault: Path) -> bool:
    """`prefs.json` içinde `"gelistirme": false` modu kapatır; varsayılan açık."""
    try:
        data = json.loads((Path(vault) / "prefs.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return not (isinstance(data, dict) and data.get("gelistirme") is False)


def project_rules(vault: Path, repo: Path, session_scope: str) -> str:
    """Depo kayıtlı bir projeye düşüyor ve oturum kapsamı başkaysa o projenin YALNIZ kendi kapsamındaki ders ve
    tercihleri (global kayıtlar zaten kartta). Tavanı aşan satır kesilmez, düşer; düşen sayısı yazılır."""
    pid = projects.resolve_scope(vault, str(repo))
    if pid in (schema.GLOBAL_SCOPE, session_scope):
        return ""
    from . import index, inject, kisaid
    conn = index.connect(vault)
    try:
        rows = conn.execute(
            "SELECT * FROM notes_meta WHERE action IS NULL AND visibility != 'private' AND kind IN ('lesson','preference') "
            "AND (scope = ? OR (kind='lesson' AND (',' || applies_to || ',') LIKE ?)) "
            "ORDER BY CASE kind WHEN 'lesson' THEN 0 ELSE 1 END, created DESC, id ASC",
            (pid, f"%,{pid},%")).fetchall()
        # Bütün okuyucular gibi geçerlilikle süzülür: supersede/itirazlı/arşiv/unutulmuş kural etkin diye girmez
        # (unutulmuş kaydın metinden türeyen kimliği de sızmaz).
        state = index.validity(conn)
        rows = [r for r in rows if state.get(r["id"]) == "active"]
        labels = (kisaid.labels([r["id"] for r in rows if r["kind"] != "doc"], kisaid.universe(conn))
                  if rows and inject.short_ids_enabled(vault) else {})
    finally:
        conn.close()
    if not rows:
        return ""
    head = f"Rules of project `{pid}` (from bellek; apply these):"
    out, used, dropped = [head], len(head), 0
    for r in rows:
        line = inject._line(r, label=labels.get(r["id"]))
        if used + len(line) + 1 > PROJECT_RULES_CHARS:
            dropped += 1
            continue
        out.append(line)
        used += len(line) + 1
    if dropped:
        out.append(f"(+{dropped} more: `./bellek recall \"<words>\"`)")
    return "\n".join(out)


def protocol(vault: Path, repo: Path, session_scope: str) -> str:
    text = PROTOCOL.format(repo=repo)
    try:
        rules = project_rules(vault, repo, session_scope)
    except Exception:  # noqa: BLE001 — fail-open: proje kuralları gelmezse protokol yine girer
        rules = ""
    return f"{text}\n\n{rules}" if rules else text


def test_reason(n_files: int, repo: str, blocking: bool) -> str:
    tail = ("This reminder appears once until a test runs." if blocking
            else "This note appears once until a test runs.")
    head = ("bellek: code was changed after the last test run" if blocking
            else "bellek: the previous turn ended with code changed after the last test run")
    return (f"{head} ({n_files} code file(s) in {repo}). Before saying it works: run the project's tests or build "
            "now and report the result with its output; if no test applies (no test suite, or the change cannot be "
            f"tested), say so in one sentence. {tail}")


# --- Claude Code oturum dökümü ---------------------------------------------------------------------------------
# Claude Code'da PostToolUse yalnız yazma araçlarında çalışır (her Bash çağrısına bir kanca süreci eklememek için);
# test komutları tur sonunda dökümden okunur. Döküm güvenilmez veridir: yalnız bilinen alanlar okunur, satır
# bozuksa atlanır. Okuma son TRANSCRIPT_TAIL baytla sınırlıdır.
TRANSCRIPT_TAIL = 4 * 1024 * 1024
_CLAUDE_EDIT = {"Edit", "Write", "MultiEdit", "NotebookEdit"}


def _tool_uses(transcript: Path):
    try:
        size = transcript.stat().st_size
        with transcript.open("rb") as f:
            if size > TRANSCRIPT_TAIL:
                f.seek(size - TRANSCRIPT_TAIL)
                f.readline()  # yarım satırı at
            data = f.read()
    except OSError:
        return
    for raw in data.splitlines():
        try:
            d = json.loads(raw)
        except ValueError:
            continue
        # Yalnız modelin kendi satırları: döküm `api-request-blob` gibi kayıtlarda aynı araç çağrılarını SONRADAN
        # yineler (canlı gözlem, Claude Code 2.1.330); onları okumak testten sonra sahte bir düzenleme sayardı.
        if not isinstance(d, dict) or d.get("type") != "assistant":
            continue
        msg = d.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        if not isinstance(content, list):
            continue
        for c in content:
            if isinstance(c, dict) and c.get("type") == "tool_use" and isinstance(c.get("input"), dict):
                yield str(c.get("id") or ""), str(c.get("name") or ""), c["input"]


def dirty_from_transcript(vault: Path, transcript, cwd: str | None = None) -> tuple[str, list[str], str] | None:
    """Son test komutundan sonra kod düzenlemesi varsa (bölüm anahtarı, düzenlenen dosyalar, depo); yoksa None.
    Bölüm anahtarı test sonrası ilk düzenlemenin araç kimliğidir: aynı bölüm için hatırlatma tekrarlanmaz."""
    if not isinstance(transcript, str) or not transcript:
        return None
    p = Path(transcript).expanduser()
    if not p.is_file():
        return None
    key, files, repo = None, [], None
    for tid, name, ti in _tool_uses(p):
        if name == "Bash" and is_test_command(ti.get("command")):
            key, files, repo = None, [], None
        elif name in _CLAUDE_EDIT:
            fp = ti.get("file_path") or ti.get("notebook_path")
            r = code_repo(vault, fp, cwd) if isinstance(fp, str) and fp else None
            if r is None:
                continue
            if key is None:
                key = tid or f"{fp}"
            if fp not in files:
                files.append(fp)
            repo = str(r)
    return (key, files, repo) if key else None


def env_off() -> bool:
    return os.environ.get("BELLEK_GELISTIRME") == "0"
