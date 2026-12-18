"""Kabuk komutu kapısı (S-46): korumalı vault yoluna YAZAN kabuk komutunu sezer.

S-43'ün kesin tespiti (bayt özeti, git, doctor, Stop) güvence olarak kalır; bu modül onun önüne
en iyi çaba bir ÖNLEME katmanı koyar. Sezgiseldir ve bilinçli olarak sınırlıdır:

- Görülenler: yönlendirmeler (`>`, `>>`, `&>`, `N>`, `>|`), yazan komutlar (touch, rm, mv, cp, ln, tee,
  truncate, mkdir, chmod…, `sed -i`, `perl -i`, `dd of=`, `sort -o`, `curl -o`, `wget -O`, `unzip -d`),
  `find … -delete/-exec`, `xargs <yazan komut>`, sarmalayıcılar (sudo, env, timeout, nohup…), `cd`/`pushd`
  ile değişen dizin, `bash -c` / `$(…)` / ters tırnak içi komutlar ve `bellek devret --test` komutu (özyinelemeli), heredoc gövdeleri
  (kabuk ya da yorumlayıcı kodu), yorumlayıcı satır içi kodu (`python3 -c`, `node -e`…: yazma belirtisi +
  korumalı yol dizgesi), vault deposunda çalışma ağacını ya da `.git`'i değiştiren git alt komutları,
  ağa yazan `gh` alt komutları (`gh repo create`, `gh api -X POST`…; S-61: ağ yazımı yalnız onaylı motor
  komutlarından).
- Görülmeyenler: çözümlenemeyen değişken (`$X/notes`), betik dosyası (`python3 x.py`, `sh x.sh`),
  başka araçla yazılmış dolaylı yollar. Bunlar için güvence S-43'tür.

Windows: kapı bash anlamını modeller (Claude Code Bash aracını Git Bash'te koşturur); `/c/x` gibi MSYS yolları
`_win_word` ile yerel yola çevrilir. PowerShell/cmd anlamı kapsam dışıdır; hangi hostun Windows'ta hangi kabuğu
kullandığı Claude Code dışında doğrulanmadı.

Bu modül YAPMAZ: karar vermez (yol başına karar `gate`'tedir), dosya yazmaz.
"""

from __future__ import annotations

import fnmatch
import glob
import os
import re
import shlex
from pathlib import Path

from . import pykod

# Kabuk komutu taşıyan araç adları (Claude Code `Bash`, Codex `shell`/`exec_command`, Gemini vb.).
SHELL_TOOLS = frozenset({"Bash", "bash", "shell", "exec_command", "local_shell", "run_shell_command",
                         "run_terminal_cmd", "terminal", "run_command", "send_command_input"})  # son ikisi agy
SHELLS = frozenset({"bash", "sh", "zsh", "dash", "ksh", "fish", "busybox"})
INTERPRETERS = frozenset({"python", "python3", "python2", "pypy", "pypy3", "perl", "ruby", "node", "nodejs",
                          "deno", "bun", "php", "lua", "tclsh", "Rscript"})
WRAPPERS = frozenset({"sudo", "doas", "env", "nice", "nohup", "time", "command", "exec", "builtin", "timeout",
                      "stdbuf", "ionice", "chronic", "unbuffer", "setsid", "flock"})
# Bütün seçenek dışı argümanları hedef olan komutlar.
WRITE_ALL = frozenset({"ed", "touch", "rm", "rmdir", "unlink", "shred", "truncate", "mkdir", "chmod", "chown", "chgrp",
                       "setfacl", "chattr", "mv", "tee", "mkfifo", "mknod"})
# Vault kökü ya da atasına yöneldiğinde vault'u da yok eden / değiştiren yıkıcı komutlar.
DESTRUCTIVE_ALL = frozenset({"rm", "rmdir", "unlink", "shred", "truncate"})
RECURSIVE_DESTRUCTIVE = frozenset({"chmod", "chown", "chgrp"})
# Hedefi son argüman (ya da `-t X`) olan komutlar.
WRITE_DEST = frozenset({"cp", "ln", "install", "rsync", "scp"})
# Seçenek değeri hedef olan komutlar: komut → seçenekler.
OPT_TARGET = {"sort": ("-o", "--output"), "curl": ("-o", "--output"), "wget": ("-O", "--output-document"),
              "unzip": ("-d",), "tar": ("-C", "--directory"), "patch": ("-o", "--output")}
# Dosyayı YERİNDE değiştiren/yanına yazan sıkıştırıcılar (`-c/--stdout` ve liste/sınama kipleri yazmaz).
COMPRESSORS = frozenset({"gzip", "gunzip", "bzip2", "bunzip2", "xz", "unxz", "lzma", "unlzma", "zstd", "unzstd"})
# Kabuk ayrılmış sözcükleri: `then rm x`, `do rm x`, `{ rm x; }`, `! rm x` gerçek komutun önündeki anahtar sözcüktür.
RESERVED = frozenset({"if", "then", "elif", "else", "fi", "do", "done", "while", "until", "for", "case", "esac",
                      "{", "}", "!", "function", "select", "coproc"})
# Çıktısı DOSYA İÇERİĞİ olan üreticiler: `cat notes/a | xargs …` içindeki yol bir okumadır, hedef değil.
CONTENT_READERS = frozenset({"cat", "tac", "head", "tail", "less", "more", "jq", "curl", "wget", "zcat", "nl", "wc"})
# Vault deposunda çalışma ağacını, indeksi ya da referansları değiştiren git alt komutları.
GIT_WRITE = frozenset({"add", "commit", "checkout", "switch", "restore", "reset", "clean", "stash", "merge",
                       "rebase", "pull", "cherry-pick", "revert", "am", "apply", "rm", "mv", "gc", "prune",
                       "update-ref", "update-index", "init", "fetch", "push", "notes", "worktree", "filter-branch",
                       "filter-repo", "replace", "symbolic-ref", "read-tree", "checkout-index", "sparse-checkout",
                       "submodule", "remote", "maintenance", "repack", "lfs"})
GIT_READ_UNLESS_ARGS = frozenset({"branch", "tag", "config"})
GIT_CONFIG_READ = frozenset({"--get", "--get-all", "--get-regexp", "--list", "-l", "--show-origin"})

_OPS = set("();<>|&")
_REDIR = re.compile(r"^(?:\d*|&)(?:>>?|>\||>&)$|^&>>?$")
_HEREDOC = re.compile(r"<<(-?)\s*(['\"]?)([A-Za-z_][\w.-]*)\2")
_SUBST = re.compile(r"\$\(([^()]*(?:\([^()]*\)[^()]*)*)\)|`([^`]*)`")
_CODE_WRITE = re.compile(
    r"open\s*\([^)]*,\s*['\"][^'\"]*[wax+]|\.write(?:_text|_bytes|lines)?\s*\(|\bunlink|\bremove\b|rmtree|"
    r"\brename|\.replace\s*\(|shutil\.|os\.system|subprocess|\btruncate|\bmkdir|\btouch\b|writeFile|appendFile|"
    r"rmSync|unlinkSync|renameSync|File\.(?:write|delete|open)|FileUtils|\bsystem\s*\(|`|copyfile|copy2?\b|"
    r"\bmove\b|chmod|symlink|\blink\s*\(")
_ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=.*")
_STR = re.compile(r"""(['"])((?:\\.|(?!\1).)*?)\1""")
_MAX_DEPTH = 6
_MAX_GLOB = 500


def command_text(tool_input) -> str | None:
    """Araç girdisinden kabuk betiği. Liste biçiminde (`["bash", "-lc", "…"]`) kabuk `-c` dizgesi alınır."""
    if not isinstance(tool_input, dict):
        return None
    v = tool_input.get("command", tool_input.get("cmd"))
    if isinstance(v, str):
        return v
    if isinstance(v, list) and v and all(isinstance(x, str) for x in v):
        if _cmd(v[0]) in SHELLS:
            for i, a in enumerate(v[1:-1], 1):
                if a.startswith("-") and not a.startswith("--") and "c" in a[1:]:
                    return v[i + 1]
        return shlex.join(v)
    return None


class _Ctx:
    """Betik boyunca izlenen durum: çalışma dizini (çözülemeyen `cd`'den sonra None: göreli yol hedef
    sayılmaz, mutlak yol yine denetlenir) ve betikte atanan değişkenler (`S=/x`, `export S=/x`)."""

    __slots__ = ("cwd", "env")

    def __init__(self, cwd: Path | None, env: dict | None = None):
        self.cwd, self.env = cwd, dict(env or {})


_NT = os.name == "nt"


def _cmd(word: str) -> str:
    """Komut sözcüğünün adı (`/usr/bin/rm` → `rm`). Windows (Git Bash): NTFS harf duyarsızdır ve `.exe` örtüktür;
    `RM.EXE`, `rm.exe` ve `rm` aynı programdır, ad küçük harfe indirilir ve `.exe` atılır."""
    name = Path(word).name
    if _NT:
        name = name.lower()
        if name.endswith(".exe"):
            name = name[:-4]
    return name


def write_targets(script: str, cwd: str, vault: Path | None = None) -> list[str]:
    """Betiğin yazdığı (oluşturduğu, değiştirdiği, sildiği) mutlak yollar. Glob vault'ta açılır; desen de
    hedeftir (henüz olmayan dosya). Sıra korunur, tekrar yok."""
    out: list[str] = []
    _script(script, _Ctx(Path(cwd)), out, vault, 0)
    return list(dict.fromkeys(out))


class _PushOut(list):
    """Yazma hedefi listesi + betikteki `git push` çağrıları (aynı özyinelemeli çözümleme tek geçişte)."""

    def __init__(self):
        super().__init__()
        self.pushes: list[tuple[Path | None, list[str]]] = []


class _CodeOut(list):
    """Yazma hedefi listesi + betikteki yorumlayıcı kodları (`python3 -c`, `node -e`, yorumlayıcı heredoc gövdesi)."""

    def __init__(self):
        super().__init__()
        self.codes: list[str] = []


class _KomutOut(list):
    """Yazma hedefi listesi + betikteki bütün basit komutlar (sarmalayıcısız sözcükler, çözülemeyen ad dahil)."""

    def __init__(self):
        super().__init__()
        self.komutlar: list[tuple[list[str], str | None]] = []


def commands(script: str, cwd: str) -> list[tuple[list[str], str | None]]:
    """Betiğin çalıştırdığı basit komutlar (`bash -c`, `$(…)`, `eval`, python alt süreçleri dahil) ve dizinleri."""
    out = _KomutOut()
    _script(script or "", _Ctx(Path(cwd)), out, None, 0)
    return out.komutlar


def interpreter_code(script: str, cwd: str, vault: Path | None = None) -> list[str]:
    """Betikte yorumlayıcıya verilen kod metinleri (`bash -c`, `$(…)`, `eval` içindekiler dahil). Köprü kapısı
    (`bridgegate`) çözülemeyen yol kuran kodu metninden değerlendirir."""
    out = _CodeOut()
    _script(script, _Ctx(Path(cwd)), out, vault, 0)
    return out.codes


def push_calls(script: str, cwd: str, vault: Path | None = None) -> list[tuple[Path | None, list[str]]]:
    """Betikteki `git push` çağrıları: (deponun çalışma ağacı kökü | çözülemediyse None, `push` sonrası argümanlar).
    `cd`, `git -C`, `bash -c`, `$(…)`, `eval` vb. yazma hedefleriyle aynı biçimde izlenir."""
    out = _PushOut()
    _script(script, _Ctx(Path(cwd)), out, vault, 0)
    return out.pushes


# ---------------------------------------------------------------- betik → satır → bölüm

def _script(script: str, cwd: Path, out: list, vault, depth: int) -> Path:
    if depth > _MAX_DEPTH or not script:
        return cwd
    lines, bodies = _strip_heredocs(script.replace("\\\n", " "))
    for i, line in enumerate(lines):
        for inner in _substitutions(line):
            _script(inner, cwd, out, vault, depth + 1)
        cwd = _line(line, cwd, out, vault, depth, bodies.get(i, []))
    return cwd


_SQ, _DQ = "'", '"'


def _quote_scan(line: str) -> tuple[str | None, int]:
    """Satırı tırnak farkındalığıyla tara: (satır sonunda açık kalan tırnak, tırnak dışı yorumun başladığı indeks ya da -1).
    Yorum yalnız sözcük başındaki `#`dir (`a#b` yorum değildir: kabuk gibi)."""
    q, i, n = None, 0, len(line)
    while i < n:
        c = line[i]
        if q == _SQ:
            if c == _SQ:
                q = None
        elif q == _DQ:
            if c == "\\":
                i += 1
            elif c == _DQ:
                q = None
        elif c == "\\":
            i += 1
        elif c in "'\"":
            q = c
        elif c == "#" and (i == 0 or line[i - 1] in " \t;&|()<>"):
            return None, i
        i += 1
    return q, -1


def _strip_heredocs(script: str) -> tuple[list[str], dict[int, list[str]]]:
    """Heredoc gövdeleri satırlardan ayrılır (gövde metni komut sayılmaz); gövde başlatan satıra bağlanır."""
    src, lines, bodies, i = script.split("\n"), [], {}, 0
    while i < len(src):
        line = src[i]
        i += 1
        merged = False
        # Tırnak bir sonraki satıra taşıyorsa (çok satırlı `bash -c '…'`, `python3 -c "…"`) satırlar birleşir:
        # parçalı tokenlaşma gövdeyi görünmez kılar ve artık tırnak parçası yolu bozardı.
        while _quote_scan(line)[0] and i < len(src):
            line += "\n" + src[i]
            i += 1
            merged = True
        lines.append(line)
        for m in ([] if merged else _HEREDOC.finditer(line)):
            dash, word, body = m.group(1), m.group(3), []
            while i < len(src):
                ln = src[i]
                i += 1
                if (ln.lstrip("\t") if dash else ln) == word:
                    break
                body.append(ln)
            bodies.setdefault(len(lines) - 1, []).append("\n".join(body))
    return lines, bodies


def _substitutions(line: str) -> list[str]:
    return [a or b for a, b in _SUBST.findall(line) if (a or b).strip()]


def _merge_cmdsubst(tokens: list[str]) -> list[str]:
    """`shlex(..., punctuation_chars=True)` `$(…)` ifadesini `$`, `(`, …, `)` diye parçalar; tek sözcükte birleştir."""
    out: list[str] = []
    i, n = 0, len(tokens)
    while i < n:
        t = tokens[i]
        if t.endswith("$") and i + 1 < n and tokens[i + 1] == "(":
            buf = [t, "("]
            depth, j = 1, i + 2
            while j < n and depth > 0:
                if tokens[j] == "(":
                    depth += 1
                elif tokens[j] == ")":
                    depth -= 1
                buf.append(tokens[j])
                j += 1
            tail = buf[-1] if depth == 0 else ""
            mid = buf[2:-1] if depth == 0 else buf[2:]
            out.append("".join(buf[:2]) + " ".join(mid) + tail)
            i = j
        else:
            out.append(t)
            i += 1
    return out


def _tokens(line: str) -> list[str]:
    cut = _quote_scan(line)[1]
    if cut >= 0:
        line = line[:cut]
    try:
        lex = shlex.shlex(line, posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        lex.commenters = ""  # yorumu `_quote_scan` kesti; shlex sözcük ortasındaki `#`yi de keserdi
        # `);`, `)&&`, `))` tek belirteç gelir: ayrılmazsa ikame kapanmaz, satırdaki sonraki komutlar görünmez kalır.
        return _merge_cmdsubst([x for t in lex for x in (re.findall(r"\)|[^)]+", t) if ")" in t and set(t) <= _OPS else [t])])
    except ValueError:  # kapanmamış tırnak: kaba bölme (sezgi yine çalışsın)
        return re.findall(r"[^\s;&|<>()]+|[;&|<>()]+", line)


def _segments(tokens: list[str]) -> list[list[str]]:
    segs, cur = [], []
    for t in tokens:
        if t and set(t) <= _OPS and not _REDIR.match(t) and t not in ("<", "<<", "<<<", "<<-", "<>"):
            if cur:
                segs.append(cur)
            cur = []
        else:
            cur.append(t)
    if cur:
        segs.append(cur)
    return segs


def _line(line: str, cwd: Path, out: list, vault, depth: int, bodies: list[str]) -> Path:
    segs = _segments(_tokens(line))
    for k, seg in enumerate(segs):
        feeder = segs[k - 1] if k else []
        # `echo '…' | sh`: önceki bölümün metni kabuğa girer (E-3).
        sbox: list = []
        sh = _unwrap([w for w in seg if not _REDIR.match(w)], cwd, sbox)
        if feeder and sh and _cmd(sh[0]) in SHELLS and _flag_value(sh[1:], "c") is None:
            fw = _unwrap(feeder, cwd)
            if fw and _cmd(fw[0]) in ("echo", "printf"):
                texts = [a for a in fw[1:] if not a.startswith("-")]
                for t in [" ".join(texts), *texts]:
                    _script(t, _chdir_ctx(sbox, cwd), out, vault, depth + 1)
        cwd = _segment(seg, cwd, out, vault, depth, bodies, _feed_words(feeder))
    return cwd


def _read_candidates(word: str, cwd: Path, vault) -> list[str]:
    """xargs girdi dosyası vault içindeyse ve okunabilir düz dosyaysa: en çok 64 KiB / 200 satır, satırlardaki
    sözcükler aday (en iyi çaba). Aksi halde boş."""
    if vault is None:
        return []
    p = _resolve(word, cwd)
    if p is None:
        return []
    try:
        rp, rv = p.resolve(), Path(vault).resolve()
        if not (rp == rv or rv in rp.parents) or not rp.is_file():
            return []
        with open(rp, "rb") as f:
            data = f.read(65536)
    except OSError:
        return []
    out: list[str] = []
    for ln in data.decode("utf-8", "replace").splitlines()[:200]:
        out += ln.split()
    return out


def _feed_words(seg: list[str]) -> list[str]:
    """`xargs`'a boru ile giren önceki bölümün olası yol sözcükleri. İçerik okuyucular (`cat`…) yol vermez."""
    w, skip = [], False
    for t in seg:
        if skip:
            skip = False
        elif _REDIR.match(t) or t in ("<", "<<", "<<<", "<<-", "<>"):
            skip = True
        else:
            w.append(t)
    w = _unwrap(w)
    if not w or _cmd(w[0]) in CONTENT_READERS:
        return []
    return [a for a in w[1:] if not a.startswith("-") and not (set(a) <= _OPS)]


# ---------------------------------------------------------------- bölüm (tek basit komut)

def _chdir_ctx(chdir: list, ctx: "_Ctx") -> "_Ctx":
    """`env -C` dizinleriyle YEREL bağlam: kabuğun kendi dizini değişmez. Çözümlenemeyen dizin (`"$TMPDIR"`) göreli
    yolları bilinmez yapar (`cd` gibi): eski dizinde kalmak yanlış alarm verirdi."""
    if not chdir:
        return ctx
    local = _Ctx(ctx.cwd, ctx.env)
    for d in chdir:
        local.cwd = _resolve(d, local)
    return local


def _segment(seg: list[str], cwd: Path, out: list, vault, depth: int, bodies: list[str], line_words) -> Path:
    """Tek basit komut. `env -C` ile çalışan komut yerel dizinde çözümlenir; dönen bağlam kabuğunkidir (RR-13)."""
    box: list = []
    res = _segment_in(seg, cwd, out, vault, depth, bodies, line_words, box)
    return cwd if box else res


def _segment_in(seg: list[str], cwd: Path, out: list, vault, depth: int, bodies: list[str], line_words,
                box: list) -> Path:
    words, redir, herestr, infile = [], [], [], []
    i = 0
    while i < len(seg):
        t = seg[i]
        if _REDIR.match(t):
            if i + 1 < len(seg):
                tgt = seg[i + 1]
                if not (t.endswith("&") and (tgt.isdigit() or tgt == "-")):
                    redir.append(tgt)
            i += 2
            continue
        if t in ("<", "<<", "<<<", "<<-", "<>"):
            if t == "<>" and i + 1 < len(seg):
                redir.append(seg[i + 1])
            if t == "<" and i + 1 < len(seg):
                infile.append(seg[i + 1])
            if t == "<<<" and i + 1 < len(seg):
                herestr.append(seg[i + 1])  # `bash <<< 'rm x'`: here-string kabuk kodudur
            i += 2
            continue
        words.append(t)
        i += 1
    for r in redir:
        _add(r, cwd, out, vault)
    assigns = words[1:] if words and words[0] in ("export", "declare", "local", "readonly") else words
    if assigns and all(_ASSIGN.fullmatch(w) for w in assigns):
        for w in assigns:  # yalnız atamadan oluşan bölüm: değişken betiğin geri kalanında geçerli
            k, v = w.split("=", 1)
            cwd.env[k] = _expand(v, cwd)
        return cwd
    pre = words
    words = _unwrap(words, cwd, box)
    if not words:
        return cwd
    if isinstance(out, _KomutOut):
        out.komutlar.append((list(words), str(cwd.cwd) if cwd.cwd is not None else None))
    if box:  # yönlendirmeler yukarıda kabuğun dizininde çözüldü; komutun kendisi `env -C` dizininde çalışır
        cwd = _chdir_ctx(box, cwd)
    if _unresolvable_cmd(words[0]):
        for a in _plain_args(words[1:]):
            _add(a, cwd, out, vault)
        for a in words[1:]:
            if a.startswith("-") and "=" in a:
                _add(a.split("=", 1)[1], cwd, out, vault)
        return cwd
    name = _cmd(words[0])
    args = words[1:]
    if name in ("cd", "pushd"):
        dest = next((a for a in args if not a.startswith("-")), os.path.expanduser("~"))
        cwd.cwd = _resolve(dest, cwd)
        return cwd
    if name == "eval":
        _script(" ".join(args), cwd, out, vault, depth + 1)
        return cwd
    if name in ("su", "runuser", "sg"):
        code = _flag_value(args, "c")
        if code is not None:
            _script(code, cwd, out, vault, depth + 1)
        return cwd
    if name == "xargs":
        xbox: list = []
        inner = _unwrap(_drop_opts(args), cwd, xbox)
        xctx = _chdir_ctx(xbox, cwd)
        if inner and (_cmd(inner[0]) in WRITE_ALL | WRITE_DEST | COMPRESSORS or _cmd(inner[0]) in ("sed", "perl")
                      or _unresolvable_cmd(inner[0])):
            # hedef stdin'den gelir: boru besleyicisi, here-string ve vault içi okunabilir girdi dosyası (`< F`, `-a F`)
            extra = [w for h in herestr for w in h.split()]
            files = list(infile)
            for k, a in enumerate(args):
                if a == "-a" and k + 1 < len(args):
                    files.append(args[k + 1])
                elif a.startswith("--arg-file="):
                    files.append(a.split("=", 1)[1])
                elif a == "--arg-file" and k + 1 < len(args):
                    files.append(args[k + 1])
            for f in files:
                extra += _read_candidates(f, cwd, vault)
            add = _add_destructive if (inner and _cmd(inner[0]) in DESTRUCTIVE_ALL) else _add
            for w in [*line_words, *extra]:
                if not w.startswith("-") and w not in ("xargs",):
                    add(w, xctx, out, vault)
        if inner:
            _segment(inner, xctx, out, vault, depth, bodies, line_words)
        return cwd
    if name in SHELLS:
        code = _sh_c(args, cwd)
        if code is not None:
            _script(code, cwd, out, vault, depth + 1)
        for b in [*bodies, *herestr]:
            _script(b, cwd, out, vault, depth + 1)
        return cwd
    if name in INTERPRETERS or re.fullmatch(r"python\d(\.\d+)?", name):
        code = _flag_value(args, "c") if name.startswith(("python", "pypy")) else _flag_value(args, "e")
        if name in ("perl", "ruby") and any(a.startswith("-") and not a.startswith("--") and "i" in a[1:] for a in args):
            for a in _plain_args(args, consumes=("-e", "-E", "-I", "-M")):
                _add(a, cwd, out, vault)
        for c in ([code] if code is not None else []) + list(bodies):
            if isinstance(out, _CodeOut):
                out.codes.append(c)
            _code(c, cwd, out, vault, name, depth)
        return cwd
    if name == "mv":
        t_opt = _opt_value(args, ("-t", "--target-directory"))
        plain = _plain_args(args, consumes=("-t", "--target-directory", "-S", "--suffix"))
        if t_opt:
            _add(t_opt, cwd, out, vault)
            for a in plain:
                _add_destructive(a, cwd, out, vault)
        elif len(plain) >= 2:
            for a in plain[:-1]:
                _add_destructive(a, cwd, out, vault)
            _add(plain[-1], cwd, out, vault)
        else:
            for a in plain:
                _add_destructive(a, cwd, out, vault)
        return cwd
    if name == "rename":
        for a in _plain_args(args, consumes=("-e", "-E")):
            _add_destructive(a, cwd, out, vault)
        return cwd
    if name in WRITE_ALL:
        rec = name in RECURSIVE_DESTRUCTIVE and any(
            a == "--recursive" or (a.startswith("-") and not a.startswith("--") and "R" in a[1:]) for a in args)
        add = _add_destructive if (name in DESTRUCTIVE_ALL or rec) else _add
        for a in _plain_args(args):
            add(a, cwd, out, vault)
        return cwd
    if name in COMPRESSORS:
        if not ("--stdout" in args or "--to-stdout" in args or any(
                a.startswith("-") and not a.startswith("--") and set(a[1:]) & set("ctl") for a in args)):
            for a in _plain_args(args):
                _add(a, cwd, out, vault)
        return cwd
    if name in ("awk", "gawk"):
        if "--inplace" in args or any(a == "inplace" for a in args) and "-i" in args:
            plain = _plain_args(args, consumes=("-i", "-f", "-v", "-F", "--include", "--file", "--assign"))
            for a in (plain if "-f" in args else plain[1:]):
                _add(a, cwd, out, vault)
        return cwd
    if name == "patch":
        for a in _plain_args(args, consumes=("-i", "-o", "-d", "-r", "-p", "-F", "-B", "-z", "-D", "--input", "--output",
                                             "--directory", "--reject-file", "--strip"))[:1]:
            _add(a, cwd, out, vault)  # `patch DOSYA …`: ilk konumsal argüman değiştirilen dosyadır
        d = _opt_value(args, ("-d", "--directory"))
        if d:
            _add(d, cwd, out, vault)
        o = _opt_value(args, OPT_TARGET["patch"])
        if o:
            _add(o, cwd, out, vault)
        return cwd
    if name == "tar":
        mode = args[0].lstrip("-") if args and not args[0].startswith("--") else ""
        # S-81: kip harfleri yalnız ilk sözcükte değil, her kısa seçenek kümesinde olabilir (`tar -C d -cf OUT .`).
        letters, dirs, tocmd = _tar_scan(args)
        creating = bool(letters & set("cru")) or any(a in ("--create", "--append", "--update") for a in args)
        listing = "t" in letters or "--list" in args
        if creating:  # arşivin kendisi yazılır (`tar -cf OUT …`, `tar cf OUT …`)
            f = _opt_value(args, ("--file",))
            if f is None and "f" in mode and len(args) > 1:
                f = args[1]
            if f is None:
                for k, a in enumerate(args):
                    if a.startswith("-") and not a.startswith("--") and "f" in a[1:]:
                        rest = a[a.index("f", 1) + 1:]
                        f = rest or (args[k + 1] if k + 1 < len(args) else None)
                        break
            if f:
                _add(f, cwd, out, vault)
        # `-C DIR`: açarken yazılan yer; oluştururken/listelerken yalnız okunan kaynak klasördür (S-81 yanlış alarm).
        # Birden çok `-C` sırayla geçerlidir (her biri öncekine göre); hepsi aday hedeftir.
        if dirs and not creating and not listing:
            local = _Ctx(cwd.cwd, cwd.env)
            for d in dirs:
                _add(d, local, out, vault)
                local.cwd = _resolve(d, local)
        # RR-12: `-C`'siz açma bulunulan dizine yazar; stdout'a açma (`-O`, `--to-stdout`, `--to-command`) yazmaz.
        extracting = "x" in letters or any(a in ("--extract", "--get") for a in args)
        to_stdout = "O" in letters or "--to-stdout" in args or tocmd
        if extracting and not dirs and not creating and not listing and not to_stdout:
            _add(".", cwd, out, vault)
        for c in tocmd:  # `--to-command=KOMUT`: her üye için kabukta çalışır
            _script(c, cwd, out, vault, depth + 1)
        return cwd
    if name == "unzip":
        letters, d = _unzip_scan(args)
        if letters & set("cltpzZvh") or "--help" in args:
            return cwd  # liste/sına/boru/yorum kipleri yazmaz (`-d` verilse bile)
        if d:
            _add(d, cwd, out, vault)
        elif _plain_args(args, consumes=("-d", "-P", "-x")):
            _add(".", cwd, out, vault)  # RR-12: `-d`'siz açma bulunulan dizine yazar
        return cwd
    if name in WRITE_DEST:
        t_opt = _opt_value(args, ("-t", "--target-directory"))
        plain = _plain_args(args, consumes=("-t", "--target-directory", "-S", "--suffix", "-m", "--mode",
                                            "-o", "--owner", "-g", "--group", "-e"))
        if t_opt:
            _add(t_opt, cwd, out, vault)
        elif plain:
            _add(plain[-1], cwd, out, vault)
        return cwd
    if name == "sed":
        if any((a.startswith("-") and not a.startswith("--") and "i" in a[1:].split("=")[0]
                and not a.startswith("-e")) or a.startswith("--in-place") for a in args):
            has_script_opt = any(a in ("-e", "-f", "--expression", "--file") or a.startswith(("--expression=",
                                 "--file=")) for a in args)
            plain = _plain_args(args, consumes=("-e", "-f", "--expression", "--file", "-l", "--line-length"))
            for a in (plain if has_script_opt else plain[1:]):
                _add(a, cwd, out, vault)
        return cwd
    if name == "dd":
        for a in args:
            if a.startswith("of="):
                _add(a[3:], cwd, out, vault)
        return cwd
    if name in OPT_TARGET:
        v = _opt_value(args, OPT_TARGET[name])
        if v:
            _add(v, cwd, out, vault)
        return cwd
    if name == "find":
        starts = []
        for a in args:
            if a.startswith("-") or a in ("(", "!", ")"):
                break
            starts.append(a)
        starts = starts or ["."]
        k = 0
        while k < len(args):
            a = args[k]
            if a == "-delete":
                for s in starts:
                    _add_destructive(s, cwd, out, vault)
            elif a in ("-fprint", "-fprint0", "-fprintf", "-fls") and k + 1 < len(args):
                _add(args[k + 1], cwd, out, vault)
                k += 1
            elif a in ("-exec", "-execdir", "-ok", "-okdir"):
                # S-81: çalıştırılan komut çözümlenir; `{}` arama kökleriyle değişir. Yalnız o komut yazıyorsa
                # (rm, sed -i, sh -c 'rm "$1"' …) kökler hedef olur; `-exec cat {}`/`sh -c 'echo "$1"'` okumadır.
                j, cmd = k + 1, []
                while j < len(args) and args[j] not in (";", "\\;", "+"):
                    cmd.append(args[j])
                    j += 1
                k = j
                for s in starts:
                    _find_exec([w.replace("{}", s) for w in cmd], cwd, out, vault, depth)
            k += 1
        return cwd
    if name == "git":
        # Satır içi `GIT_DIR=… git …` / `env GIT_WORK_TREE=… git …`: `_unwrap` atamaları atar, git onları görür.
        gctx = _Ctx(cwd.cwd, cwd.env)
        for w in pre[: len(pre) - len(words)]:
            if _ASSIGN.fullmatch(w):
                k, v = w.split("=", 1)
                gctx.env[k] = _expand(v, cwd)
        _git(args, gctx, out, vault)
        return cwd
    if name == "gh":
        _gh(args, out, vault)
        return cwd
    return cwd


def _find_exec(cmd: list[str], cwd: "_Ctx", out: list, vault, depth: int) -> None:
    """`find -exec KOMUT … ;` komutunun yazdıklarını bulur. `sh -c 'KOD' _ {}`: KOD'daki `$1`/`$@` ardından gelen
    argümanlarla açılır; açılmasa `rm "$1"` gibi bir yazma kaçardı."""
    box: list = []
    w = _unwrap(cmd, cwd, box)
    if not w or depth > _MAX_DEPTH:
        return
    ctx = _chdir_ctx(box, cwd)
    if _cmd(w[0]) in SHELLS:
        code = _sh_c(w[1:], ctx)
        if code is not None:
            _script(code, ctx, out, vault, depth + 1)
        return
    _segment(w, _Ctx(ctx.cwd, ctx.env), out, vault, depth + 1, [], [])


def _sh_c(args: list[str], ctx: "_Ctx") -> str | None:
    """`sh -c KOD [ARG0 ARG1 …]`: KOD; ek argümanlar varsa `$0`/`$1`/`$@` onlarla açılır (RR-16; `find -exec` de
    kullanır). Ek argüman yoksa KOD olduğu gibi döner (eski davranış). `-c --` desteklenir."""
    for k, a in enumerate(args):
        if a.startswith("-") and not a.startswith("--") and "c" in a[1:]:
            rest = args[k + 1:]
            if rest and rest[0] == "--":
                rest = rest[1:]
            if not rest:
                return None
            code, pos = rest[0], [_expand(v, ctx) for v in rest[1:]]
            if not pos:
                return code

            return _expand_positional(code, pos)
    return None


_POSREF = re.compile(r"\$(?:\{(\d|[@*])\}|(\d|[@*]))")


def _expand_positional(code: str, pos: list[str]) -> str:
    """`$0`…`$9`, `$@`, `$*` (ve `${…}`) değerleri, tırnak durumuna göre: tek tırnak içinde dokunulmaz; çift tırnak
    içinde değer kaçırılarak yerleştirilir (`"$1/a.md"` boşluklu yolda da tek sözcük; `"$@"` ayrı sözcükler);
    tırnak dışında `shlex.quote` ile. Eskiden `shlex.quote` çift tırnak İÇİNE de konuyordu (`rm "'a b'"`)."""
    def val(d: str) -> str:
        i = int(d)
        return pos[i] if i < len(pos) else ""

    def esc(v: str) -> str:
        return re.sub(r'([\\"$`])', r"\\\1", v)

    out, i, state = [], 0, ""
    while i < len(code):
        c = code[i]
        if state == "'":
            out.append(c)
            state = "" if c == "'" else state
            i += 1
            continue
        if c == "\\" and i + 1 < len(code):
            out.append(code[i:i + 2])
            i += 2
            continue
        if c == "'" and not state:
            state = "'"
        elif c == '"':
            state = "" if state == '"' else '"'
        elif c == "$":
            m = _POSREF.match(code, i)
            if m:
                d = m.group(1) or m.group(2)
                if d in ("@", "*"):
                    rest = pos[1:]
                    out.append('" "'.join(esc(v) for v in rest) if state else " ".join(shlex.quote(v) for v in rest))
                else:
                    out.append(esc(val(d)) if state else shlex.quote(val(d)))
                i = m.end()
                continue
        out.append(c)
        i += 1
    return "".join(out)


def _unresolvable_cmd(word: str) -> bool:
    return "$" in word or "`" in word


def _unwrap(words: list[str], ctx: "_Ctx | None" = None, chdir: list | None = None) -> list[str]:
    """Sarmalayıcıları ve `VAR=değer` öneklerini atar: `sudo -u x env A=1 timeout 5 rm f` → `rm f`.
    `chdir` verilirse `env -C DİZİN` / `-CDİZİN` / `--chdir[=]DİZİN` dizinleri sırayla eklenir (RR-13): komut o
    dizinde çalışır; zincirde her dizin bir öncekine göre çözülür (`_chdir_ctx`)."""
    w = list(words)
    for _ in range(8):
        while w and (w[0] in RESERVED or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*=.*", w[0])):
            w = w[1:]
        if not w:
            return w
        if ctx is not None:
            w[0] = _expand(w[0], ctx)
        # `busybox rm f` / `busybox ash -c …`: busybox applet çalıştırır; applet komut olarak taranır (yoksa
        # busybox kabuk sayılır, `-c` aranır, `busybox rm policy.json` yazma hedefi olmadan geçerdi).
        if _cmd(w[0]) == "busybox" and len(w) > 1 and not w[1].startswith("-"):
            w = w[1:]
            if _cmd(w[0]) in ("ash", "hush"):
                w[0] = "sh"
            continue
        if _cmd(w[0]) not in WRAPPERS:
            ic = _devret_test(w)
            return ["sh", "-c", ic] if ic is not None else w
        name, w = _cmd(w[0]), w[1:]
        while w and w[0].startswith("-"):
            opt, w = w[0], w[1:]
            if name in ("sudo", "doas") and opt in ("-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U") and w:
                w = w[1:]
            if name == "timeout" and opt in ("-s", "--signal", "-k", "--kill-after") and w:
                w = w[1:]
            if name == "flock" and opt in ("-w", "--timeout", "-E", "--conflict-exit-code") and w:
                w = w[1:]
            if name == "stdbuf" and opt in ("-i", "-o", "-e", "--input", "--output", "--error") and w:
                w = w[1:]
            if name in ("nice", "ionice") and opt in ("-n", "-c", "-t", "--adjustment", "--class", "--classdata") and w:
                w = w[1:]
            if name == "env":
                # Kısa küme (`-iC DİZİN`, `-iCDİZİN`, `-iu X`): argüman alan harfte küme biter, değer kalan ya da
                # sonraki sözcüktür. Uzun biçim `--chdir[=]D`, `--unset[=]X`, `--split-string[=]S`.
                val = None
                if opt.startswith("--"):
                    key, eq, val = opt.partition("=")
                    if key in ("--chdir", "--unset", "--split-string") and not eq and w:
                        val, w = w[0], w[1:]
                    if key != "--chdir":
                        val = None
                else:
                    for j, ch in enumerate(opt[1:], 1):
                        if ch in "uSC":
                            v = opt[j + 1:]
                            if not v and w:
                                v, w = w[0], w[1:]
                            val = v if ch == "C" else None
                            break
                if val is not None and chdir is not None:
                    chdir.append(val)
                continue
        if name == "timeout" and w and re.fullmatch(r"[\d.]+[smhd]?", w[0]):
            w = w[1:]
        if name in ("nice", "ionice") and w and re.fullmatch(r"-?\d+", w[0]):
            w = w[1:]
        if name == "flock" and w:
            w = w[1:]
            # `flock KİLİT -c 'komut'`: komut kabukta çalışır; `sh -c` gibi taransın (S-74).
            if len(w) >= 2 and w[0] in ("-c", "--command"):
                return ["sh", "-c", w[1]]
    return w


def _bellek_args(w: list[str]) -> list[str] | None:
    """`bellek …`, `./bin/bellek …`, `python3 [-I] bin/bellek …`, `python3 -m bellek[.cli] …`, `python3 bellek/cli.py …`:
    bellek'in kendi argümanları; bellek çağrısı değilse None."""
    name = _cmd(w[0])
    if name == "bellek":
        return w[1:]
    if not (name in ("python", "python3", "pypy", "pypy3") or re.fullmatch(r"python\d(\.\d+)?", name)):
        return None
    k = 1
    while k < len(w) and w[k].startswith("-") and w[k] != "-":
        a = w[k]
        if a.startswith("-m"):
            mod = a[2:] or (w[k + 1] if k + 1 < len(w) else "")
            return w[k + (1 if a[2:] else 2):] if mod in ("bellek", "bellek.cli", "bellek.__main__") else None
        if a.startswith("-c"):  # satır içi kod: bellek çağrısı değil (kod `_code` ile taranır)
            return None
        k += 2 if a in ("-W", "-X") else 1
    if k < len(w) and _cmd(w[k]) in ("bellek", "cli.py"):
        return w[k + 1:]
    return None


def _devret_test(w: list[str]) -> str | None:
    """`bellek devret --review --test KOMUT`: KOMUT proje klasöründe KABUKLA çalışır (`inceleme.run_tests`). Kapı onu
    `flock -c` gibi iç kabuk kodu sayar; yoksa yıkıcı komut onaysız geçerdi (`--test "rm -rf notes"`). Dönen kod dış
    bellek çağrısını (`--test`siz) ve `cd <--dir|--cwd>` ardından test komutlarını taşır: ikisi de taranır. Bilinçli
    olarak geniş: `--review` yoksa da, kısaltma ya da birden çok `--test` varsa da hepsi kod sayılır."""
    args = _bellek_args(w)
    if not args or "devret" not in args:
        return None
    i = args.index("devret")
    head, rest = args[:i + 1], args[i + 1:]
    kalan, testler, dizin, cwd_ = [], [], None, None
    k = 0
    while k < len(rest):
        a = rest[k]
        if a == "--":
            kalan += rest[k:]
            break
        key, eq, val = a.partition("=")
        if not a.startswith("--") and a.startswith("-d") and a != "-d":
            key, eq, val = "-d", "=", a[2:]  # `-dKLASÖR`
        if key in ("--test", "-d", "--dir") or (len(key) > 2 and "--cwd".startswith(key)):
            if not eq:
                if k + 1 >= len(rest):
                    kalan.append(a)
                    break
                val, k = rest[k + 1], k + 1
            if key == "--test":
                testler.append(val)
            else:
                kalan += [key, val]
                if key.startswith("--c"):
                    cwd_ = val
                else:
                    dizin = val
        else:
            kalan.append(a)
        k += 1
    if not testler:
        return None
    hedef = dizin or cwd_
    satirlar = [shlex.join([*w[:len(w) - len(args)], *head, *kalan])]
    if hedef:
        satirlar.append(f"cd {shlex.quote(hedef)}")
    return "\n".join(satirlar + testler)


# tar kısa seçenekleri arasında argüman alanlar: kümede ardından gelen karakterler değerdir (`-tf/a.tar.xz`'teki
# `x` kip harfi DEĞİLDİR; eskiden açma sanılıyordu).
_TAR_ARGOPT = frozenset("fCTXbHKNLgFIV")


def _tar_scan(args: list[str]) -> tuple[set, list[str], list[str]]:
    """tar seçenekleri: (kip harfleri, `-C`/`--directory` dizinleri sırayla, `--to-command` komutları). Argüman alan
    kısa seçenek kümeyi bitirir; değer kalan ya da SONRAKİ sözcüktür ve o sözcük seçenek sayılmaz (`-f -x.tar`)."""
    letters: set = set()
    dirs: list[str] = []
    tocmd: list[str] = []
    k = 0
    while k < len(args):
        a = args[k]
        if k == 0 and a and not a.startswith("-"):
            letters |= set(a)  # eski biçim: `tar xvf a.tar`
        elif a.startswith("--"):
            key, eq, val = a.partition("=")
            if key in ("--directory", "--to-command"):
                if not eq and k + 1 < len(args):
                    val, k = args[k + 1], k + 1
                (dirs if key == "--directory" else tocmd).append(val)
        elif a.startswith("-") and a != "-":
            for j, ch in enumerate(a[1:], 1):
                letters.add(ch)
                if ch in _TAR_ARGOPT:
                    val = a[j + 1:]
                    if not val and k + 1 < len(args):
                        val, k = args[k + 1], k + 1
                    if ch == "C":
                        dirs.append(val)
                    break
        k += 1
    return letters, dirs, tocmd


def _unzip_scan(args: list[str]) -> tuple[set, str | None]:
    """unzip kısa seçenekleri: (kip harfleri, `-d` dizini). `-P PAROLA`/`-d DİZİN` kümeyi bitirir; `-x` sonrası
    dışlama listesidir, harf sayılmaz (`-x*.csv`'deki `c` liste kipi DEĞİLDİR)."""
    letters: set = set()
    d = None
    k = 0
    while k < len(args):
        a = args[k]
        if a.startswith("-") and not a.startswith("--") and a != "-":
            for j, ch in enumerate(a[1:], 1):
                if ch in "Pdx":
                    val = a[j + 1:]
                    if ch != "x" and not val and k + 1 < len(args):
                        val, k = args[k + 1], k + 1
                    if ch == "d":
                        d = val
                    break
                letters.add(ch)
        k += 1
    return letters, d


def _drop_opts(args: list[str]) -> list[str]:
    i = 0
    while i < len(args) and args[i].startswith("-"):
        if args[i] in ("-I", "-i", "-n", "-L", "-P", "-d", "-E", "-s", "-a") and i + 1 < len(args):
            i += 1
        i += 1
    return args[i:]


def _plain_args(args: list[str], consumes: tuple = ()) -> list[str]:
    out, skip, end = [], False, False
    for a in args:
        if skip:
            skip = False
            continue
        if end:
            out.append(a)
        elif a == "--":
            end = True
        elif a in consumes:
            skip = True
        elif a.startswith("-") and len(a) > 1:
            continue
        else:
            out.append(a)
    return out


def _opt_value(args: list[str], opts: tuple) -> str | None:
    for k, a in enumerate(args):
        for o in opts:
            if a == o and k + 1 < len(args):
                return args[k + 1]
            if o.startswith("--") and a.startswith(o + "="):
                return a[len(o) + 1:]
            if not o.startswith("--") and a.startswith(o) and len(a) > len(o):
                return a[len(o):]
    return None


def _flag_value(args: list[str], letter: str) -> str | None:
    """`-c KOD`, `-lc KOD`, `-e KOD`: harfi taşıyan kısa seçeneğin ardındaki argüman."""
    for k, a in enumerate(args[:-1]):
        if a.startswith("-") and not a.startswith("--") and letter in a[1:]:
            return args[k + 1]
    return None


def _code(code: str, cwd: Path, out: list, vault, name: str = "", depth: int = 0) -> None:
    """Yorumlayıcı kodu. Python çözümlenir (`pykod`, S-144): yalnız yazılan ya da nereye gittiği bilinmeyen dizge aday,
    alt süreç çağrıları kabuk komutu gibi taranır. Öteki diller ve çözümlenemeyen kod: yazma belirtisi varsa koddaki
    her yol dizgesi aday hedeftir."""
    if not code or depth > _MAX_DEPTH:
        return
    s = pykod.incele(code) if name.startswith(("python", "pypy")) else None
    if s is None:
        if _CODE_WRITE.search(code):
            for _, d in _STR.findall(code):
                _kod_yolu(d, cwd, out, vault)
        return
    yerler = [cwd]
    for d in s.dizinler:
        yerler.append(_Ctx(_resolve(d, cwd), cwd.env))
    if s.yazar:
        for d, kesin in s.yollar:
            for y in yerler:
                # Kasa kökü (`"."`, yolun kendisi) bir dizindir: kod dosya yazarak ona yazamaz, yalnız silip taşıyabilir.
                p = None if kesin or s.yikici or not d else _resolve(d, y)
                if p is None or not _is_vault_or_ancestor(p, vault):
                    _kod_yolu(d, y, out, vault, kesin)
    for words, d in s.argvler:
        for y in yerler if d is None else [_Ctx(_resolve(d, cwd), cwd.env)]:
            _segment(list(words), _Ctx(y.cwd, y.env), out, vault, depth + 1, [], [])
    for metin, d in s.betikler:
        for y in yerler if d is None else [_Ctx(_resolve(d, cwd), cwd.env)]:
            _script(metin, _Ctx(y.cwd, y.env), out, vault, depth + 1)
    for k in s.kodlar:
        _code(k, cwd, out, vault, name, depth + 1)


def _kod_yolu(s: str, cwd, out: list, vault, kesin: bool = False) -> None:
    s = s.lstrip("+<>").strip()
    if s and "\n" not in s and len(s) < 400 and not re.search(r"\s{2,}|[{}]", s):
        (_add_destructive if kesin else _add)(s, cwd, out, vault)


# ---------------------------------------------------------------- git

def _git(args: list[str], cwd: Path, out: list, vault) -> None:
    gcwd, i, git_dir, work_tree = _Ctx(cwd.cwd, cwd.env), 0, None, None
    while i < len(args) and args[i].startswith("-"):
        a = args[i]
        if a == "-C" and i + 1 < len(args):
            gcwd.cwd = _resolve(args[i + 1], gcwd)
            i += 2
            continue
        if a.startswith("-C") and len(a) > 2 and not a.startswith("--"):  # bitişik `-C/yol`
            gcwd.cwd = _resolve(a[2:], gcwd)
            i += 1
            continue
        if a in ("-c", "--git-dir", "--work-tree", "--namespace", "--exec-path") and i + 1 < len(args):
            if a == "--git-dir":
                git_dir = args[i + 1]
            elif a == "--work-tree":
                work_tree = args[i + 1]
            i += 2
            continue
        if a.startswith("--git-dir="):
            git_dir = a.split("=", 1)[1]
        elif a.startswith("--work-tree="):
            work_tree = a.split("=", 1)[1]
        i += 1
    # Ortamdan gelen depo/çalışma ağacı (`export GIT_DIR=…`, satır içi atama): bayrak yoksa git onları kullanır.
    git_dir = git_dir or gcwd.env.get("GIT_DIR")
    work_tree = work_tree or gcwd.env.get("GIT_WORK_TREE")
    if i >= len(args):
        return
    sub, rest = args[i], args[i + 1:]
    if sub == "clone":  # klonun hedef klasörü bir yazma hedefidir (vault içine klon vault kapısına takılır)
        plain = _plain_args(rest, ("-b", "--branch", "-o", "--origin", "-c", "--config", "--depth", "--reference",
                                   "--separate-git-dir", "-u", "--upload-pack", "-j", "--jobs", "--filter"))
        if plain:
            dest = plain[1] if len(plain) > 1 else plain[0].rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1].removesuffix(".git")
            if dest:
                _add(dest, gcwd, out, vault)
        return
    if sub == "remote":  # S-81: `git remote`, `-v`, `show`, `get-url` okumadır; yalnız değiştiren alt komutlar yazar
        op = next((r for r in rest if not r.startswith("-")), None)
        if op not in ("add", "remove", "rm", "rename", "set-url", "set-head", "set-branches", "prune", "update"):
            return
    elif sub not in GIT_WRITE and sub not in GIT_READ_UNLESS_ARGS:
        return
    elif _git_okur(sub, rest):
        return
    if sub == "push" and isinstance(out, _PushOut):
        # Gönderim kapısı (`pushgate`): hangi depodan, hangi argümanlarla. Çözülemeyen dizin/depo None kalır;
        # bilinen dizin hiçbir deponun içinde değilse git zaten başarısız olur: kayda girmez.
        top = _git_top(gcwd, git_dir)
        if top is not None or git_dir or gcwd.cwd is None:
            out.pushes.append((top, list(rest)))
    if vault is None:
        return
    tops = [_git_top(gcwd, git_dir)]
    if work_tree:  # çalışma ağacı vault ise checkout/reset vault dosyalarını yazar (depo başka yerde olsa da)
        tops.append(_resolve(work_tree, gcwd))
    try:
        if not any(t is not None and t.resolve() == Path(vault).resolve() for t in tops):
            return
    except OSError:
        return
    out.append(str(Path(vault) / ".git" / f"(git {sub})"))


def _uzun_mu(a: str, adlar) -> bool:
    """`a` verilen uzun seçeneklerden biri ya da git'in kabul ettiği KISALTMASI mı (`--del` → `--delete`, `--rec=x`)?"""
    k = a.split("=", 1)[0]
    return len(k) > 2 and k.startswith("--") and any(x.startswith(k) for x in adlar)


_GIT_LISTE = frozenset({"-l", "--list", "--contains", "--no-contains", "--merged", "--no-merged", "--points-at",
                        "--show-current", "-r", "--remotes", "-a", "--all", "-v", "-vv", "--verbose", "--sort", "--format",
                        "--column"})
_GIT_DAL_YAZ = ("--delete", "--move", "--copy", "--force", "--set-upstream-to", "--unset-upstream", "--edit-description",
                "--track", "--create-reflog")
_GIT_CONFIG_YAZ = ("--unset", "--unset-all", "--add", "--replace-all", "--edit", "--rename-section", "--remove-section")


def _git_okur(sub: str, rest: list[str]) -> bool:
    """Yazabilen bir git alt komutunun BU kullanımı yalnız okuyor mu (S-144)? Emin olunamayan hayır."""
    poz = [r for r in rest if not r.startswith("-")]
    if sub == "fetch":  # uzak izleme adlarını tazeler; yerel dala yazan refspec (`a:b`, `+a`) ve program seçeneği hariç
        return not any(":" in r or r.startswith("+") for r in poz[1:]) and not any(
            _uzun_mu(r, ("--upload-pack", "--refmap", "--update-head-ok", "--force", "--set-upstream")) or r in ("-f", "-u")
            or r.startswith("--upload") for r in rest)
    if sub == "config":
        if any(r in GIT_CONFIG_READ for r in rest):
            return True
        if any(_uzun_mu(r, _GIT_CONFIG_YAZ) or r == "-e" for r in rest):
            return False
        if poz[:1] in (["get"], ["list"]):
            return True
        if poz[:1] in (["set"], ["unset"], ["edit"], ["rename-section"], ["remove-section"]):
            return False
        # `git config [--global] anahtar`: okuma. `--global` yazması kasanın deposuna dokunmaz; git'e kod çalıştırtan
        # anahtarlar (kanca yolu, takma ad, süzgeç, `include`…) yine korunur.
        if len(poz) <= 1:
            return True
        return "--global" in rest and not re.match(r"(core\.|alias\.|include|filter\.|diff\.|merge\.|credential|url\.|"
                                                   r"gpg|init\.|uploadpack|receive|protocol|http|ssh|sequence|pager)",
                                                   poz[0], re.I)
    if sub in ("branch", "tag"):
        kisa = {"branch": set("dDmMcCfut"), "tag": set("dasfmFu")}[sub]
        uzun = _GIT_DAL_YAZ + (("--annotate", "--sign", "--message", "--file") if sub == "tag" else ())
        for r in rest:
            if r.split("=", 1)[0] not in _GIT_LISTE and _uzun_mu(r, uzun):
                return False
            if r.startswith("-") and not r.startswith("--") and set(r[1:]) & kisa:
                return False
        suzer = _GIT_LISTE - {"-v", "-vv", "--verbose", "--sort", "--format", "--column"}
        return not poz or any(r.split("=", 1)[0] in suzer for r in rest)
    ilk = poz[0] if poz else None
    if sub == "worktree":
        return ilk == "list"
    if sub == "stash":
        return ilk in ("list", "show") and rest[:1] == [ilk]
    if sub == "notes":
        return ilk in (None, "list", "show") and not any(r.startswith("-") for r in rest[:1])
    if sub == "submodule":
        return ilk in (None, "status", "summary")
    if sub == "lfs":
        return ilk in (None, "ls-files", "status", "env", "version")
    if sub == "symbolic-ref":
        return len(poz) == 1 and not any(r in ("-d", "-m") or _uzun_mu(r, ("--delete",)) for r in rest)
    if sub == "apply":
        return any(r in ("--check", "--stat", "--numstat", "--summary") for r in rest) and not any(
            r in ("--apply", "--index", "--cached", "-3", "--3way") for r in rest)
    return False


def _gh(args: list[str], out: list, vault) -> None:
    """Ağa yazan `gh` çağrısını işaretler (S-61). Vault varsa işaret vault'un `.git`i altındadır: kapı onu korumalı yol
    sayar, düzeyini `duzey` belirler. Neyin yazdığı tek tablodan gelir (`duzey.gh_duzeyi`: okuma izin listesi)."""
    if vault is None:
        return
    from . import duzey
    d, ad = duzey.gh_duzeyi(["gh", *args])
    if d != duzey.ONAYSIZ:
        out.append(str(Path(vault) / ".git" / f"({ad})"))


def _git_top(start: "_Ctx", git_dir: str | None) -> Path | None:
    if git_dir:
        p = _resolve(git_dir, start)
        return p.parent if p is not None and p.name == ".git" else p
    if start.cwd is None:
        return None
    try:
        p = start.cwd.resolve()
    except OSError:
        return None
    for d in (p, *p.parents):
        if (d / ".git").exists():
            return d
    return None


# ---------------------------------------------------------------- yol

_VAR = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")


def _expand(word: str, ctx: "_Ctx") -> str:
    """Betikte atanan değişkenler, HOME ve (dizin biliniyorsa) PWD açılır; bilinmeyen `$X` yerinde kalır."""
    w = os.path.expanduser(word) if word.startswith("~") else word

    def sub(m):
        k = m.group(1) or m.group(2)
        if k in ctx.env:
            return ctx.env[k]
        if k == "HOME":
            return os.path.expanduser("~")
        if k == "PWD" and ctx.cwd is not None:
            return str(ctx.cwd)
        return m.group(0)
    return _VAR.sub(sub, w)


_MSYS_DRIVE = re.compile(r"^/([A-Za-z])(/.*)?$")
_DRIVE_REL = re.compile(r"^([A-Za-z]):(?![\\/])(.*)$")


def _win_word(w: str, cwd) -> str | None:
    """Windows'ta (Git Bash) kabuk sözcüğünün yerel yolu; çözülemezse ya da vault olamazsa None.

    Kapı bash anlamını modeller (Claude Code Windows'ta Bash aracını Git Bash'te koşturur; PowerShell/cmd anlamı
    kapsam dışıdır). `/c/x` → `C:\\x` (MSYS sürücü bağlama); `/tmp`, `/usr` gibi sürücüsüz yollar Git kurulumunun
    altıdır, vault olamaz → None; `C:x` sürücüye göreli: cwd aynı sürücüdeyse ona eklenir, değilse bilinmez → None."""
    from pathlib import PureWindowsPath as W
    m = _MSYS_DRIVE.match(w)
    if m:
        return str(W(m.group(1).upper() + ":" + (m.group(2) or "/")))
    if w.startswith("/") and not w.startswith("//"):
        return None
    m = _DRIVE_REL.match(w)
    if m:
        if cwd is None or W(str(cwd)).drive.upper() != m.group(1).upper() + ":":
            return None
        return str(W(str(cwd)) / m.group(2))
    if W(w).is_absolute():
        return str(W(w))
    return str(W(str(cwd)) / w) if cwd is not None else None


def _resolve(word: str, ctx: "_Ctx") -> Path | None:
    w = _expand(word, ctx)
    if "$" in w or "`" in w or not w or w == "-":
        return None
    if os.name == "nt":
        r = _win_word(w, ctx.cwd)
        return Path(r) if r is not None else None
    p = Path(w)
    if p.is_absolute():
        return p
    return ctx.cwd / p if ctx.cwd is not None else None


def _is_vault_or_ancestor(p: Path, vault: Path | None) -> bool:
    if vault is None:
        return False
    try:
        rp, rv = p.resolve(), Path(vault).resolve()
    except OSError:
        return False
    return rp == rv or rp in rv.parents


def _add_destructive(word: str, cwd: Path, out: list, vault) -> None:
    _add(word, cwd, out, vault)
    if vault is None or not isinstance(word, str) or word.startswith(("/dev/", "/proc/")):
        return
    p = _resolve(word, cwd)
    if p is not None and _is_vault_or_ancestor(p, vault):
        out.append(str(Path(vault)))


def _add(word: str, cwd: Path, out: list, vault) -> None:
    if not isinstance(word, str) or word.startswith("/dev/") or word.startswith("/proc/"):
        return
    p = _resolve(word, cwd)
    if p is None:
        return
    s = str(p)
    out.append(s)
    if any(ch in s for ch in "*?["):
        try:
            out.extend(glob.glob(s, recursive=False)[:_MAX_GLOB])
        except (OSError, ValueError, re.error):
            pass


# Öneri kararı ve `commit --onayla` insanındır. Ajan bunları kabuğundan ÇAĞIRABİLİR (S-144): motor kararı kendisi vermez,
# kullanıcıya ekranda ve Telegram'da sorar. Kapının durdurduğu tek şey TAKLİTTİR: yönlendiricinin, kullanıcı düğmeye
# bastıktan sonra kullandığı `--kanal telegram` bayrağı (argparse kısaltmaları dahil). Tırnak/ters bölü atılarak bakılır.
# Değişkenle kurulan sözcük ve betik dosyası görülmez (en iyi çaba); ikinci katman CLI'nin ajan ortamı denetimidir.
_ONERI_KANALI = re.compile(r"--kan[a-z]*[\s=]+telegram\b")


_KULLANICI_KABUGU_API = re.compile(r"/api/session/[^\s/'\"]+/shell(?![\w-])")


def user_shell_api(script: str | None) -> bool:
    """Komut OpenCode sunucusunun KULLANICI kabuğu uç noktasını (`POST /api/session/<id>/shell`) mı çağırıyor?
    Bu uç nokta OpenChamber Run düğmesinin yoludur; ajan çağırırsa kullanıcı tıklamasını taklit eder."""
    if "/shell" not in (script or ""):
        return False
    from .yetki import _drop_data_heredocs
    s = re.sub(r"[\"'\\]", "", _drop_data_heredocs(script).replace("\\\n", " "))
    return bool(_KULLANICI_KABUGU_API.search(s))


def proposal_decision(script: str | None) -> bool:
    """Komut, yönlendiricinin insan kanalı bayrağını (`--kanal telegram`) taklit ediyor mu? Yalnız gerçek çağrıya bakılır:
    not metni, commit iletisi ya da dosyaya yazılan içerik sayılmaz. `eval`/değişken komutla kurulan çağrı metinden."""
    ham = re.sub(r"[\"'\\,]", " ", (script or "").replace("\\\n", " "))
    dar = re.sub(r"[\"'\\]", "", (script or "").replace("\\\n", " "))
    if not (_ONERI_KANALI.search(ham) or _ONERI_KANALI.search(dar)):
        return False
    try:
        komutlar = commands(script, "/")
    except Exception:  # noqa: BLE001 — çözülemeyen betik: eski, geniş karar
        return True
    for w, _cwd in komutlar:
        ad = _cmd(w[0])
        if _unresolvable_cmd(w[0]) or ad == "eval":
            return True
        if ad != "bellek" and not (ad in INTERPRETERS | SHELLS and any(
                _cmd(a) in ("bellek", "cli.py") or a == "bellek.cli" for a in w[1:])):
            continue
        for k, a in enumerate(w):
            anahtar, es, deger = a.partition("=")
            if len(anahtar) > 4 and "--kanal".startswith(anahtar) and (
                    deger if es else (w[k + 1] if k + 1 < len(w) else "")) == "telegram":
                return True
    return False


# ---------------------------------------------------------------- sır okuma / sızdırma (gölge sınıf `sir_okuma`)
#
# Yazma kapısından ayrı, KARAR VERMEYEN bir sezgi: komut bir sır dosyasını (özel anahtar, `.env`, kimlik dosyası)
# içeriğini dökerek okuyor (`okuma`), kopyalıyor/arşivliyor (`kopyalama`) ya da ağa gönderiyor mu (`sizdirma`;
# okuma + ağ komutu aynı boru hattında ya da `$(…)` içinde de sızdırmadır). Sonucu `golge` kip tablosuna göre
# gölgede sayılır ya da zorlanır. Bilinçli sınırlar: listeleme/varlık denetimi (`ls`, `stat`, `test -f`), açık
# anahtar (`*.pub`), anahtarı KULLANMA (`ssh -i`, `ssh-add`, `curl --key`), `source .env` serbesttir; değişkende
# kurulan yol, betik dosyası, `xargs` girdisi, `env`/`printenv` ve Read aracı görülmez (en iyi çaba, sandbox değil).
# Bulgu yalnız sınıf, neden ve YOL adını taşır; sır değeri hiçbir zaman.

SIR_OKUYUCU = frozenset({"cat", "tac", "head", "tail", "less", "more", "most", "nl", "od", "xxd", "hexdump", "hd",
                         "base64", "base32", "basenc", "strings", "grep", "egrep", "fgrep", "rg", "ag", "awk", "gawk",
                         "mawk", "sed", "cut", "sort", "uniq", "tr", "dd", "jq", "yq", "bat", "batcat", "diff", "paste",
                         "fold", "rev", "column", "iconv", "zcat", "pr", "fmt", "expand"})
SIR_KOPYA = frozenset({"cp", "rsync", "tar", "bsdtar", "zip", "7z", "7za", "install"})
SIR_AG = frozenset({"curl", "wget", "nc", "ncat", "netcat", "socat", "scp", "sftp", "ssh", "ftp", "telnet", "http",
                    "https", "xh", "gh", "aws", "gsutil", "rclone", "s3cmd"})
# Değeri sır dosyası olsa da OKUMA/GÖNDERME olmayan seçenekler: anahtarı kullanma, çıktı dosyası, kimlik dosyası.
# ssh ailesi (`-i ANAHTAR`, `-F YAPILANDIRMA`, `rsync -e "ssh -i …"`) ve HTTP istemcileri ayrı: `curl -F` bir formdur.
_SIR_ATLA_SSH = frozenset({"-i", "-F", "-o", "-J", "-S", "-P", "-p", "-l", "-c", "-e", "--rsh"})
_SIR_ATLA = frozenset({"-o", "-O", "--output", "--output-document", "-D", "--dump-header", "-c", "--cookie-jar",
                       "--trace", "--trace-ascii", "--stderr", "--key", "--cert", "-E", "--cacert", "--capath",
                       "--proxy-key", "--proxy-cert", "--private-key", "--certificate", "--ca-certificate",
                       "--netrc-file", "--config", "-K"})
_SIR_YUKLE = frozenset({"-T", "--upload-file", "--post-file", "--body-file"})
_SSH_GUVENLI = frozenset({"config", "known_hosts", "known_hosts.old", "authorized_keys", "authorized_keys2",
                          "environment", "rc"})
_ENV_GUVENLI = frozenset({"example", "sample", "template", "tmpl", "tpl", "dist", "defaults", "default", "schema",
                          "test.example", "local.example"})
_ANAHTAR_ADI = frozenset({"id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "id_ecdsa_sk", "id_ed25519_sk"})
_ACIK_SERTIFIKA = frozenset({"cert", "certs", "certificate", "chain", "fullchain", "bundle", "ca", "cacert", "public",
                             "pub", "root", "crt"})
_GREP_SESSIZ = frozenset("qlLc")
_SIR_NEDEN = {"okuma": 1, "kopyalama": 2, "sizdirma": 3}


def _home() -> str:
    return os.path.expanduser("~")


def _sir_parts(word: str, cwd: str | None) -> tuple[tuple[str, ...], str] | None:
    """Sözcüğü (yol parçaları, gösterim etiketi) biçimine çevirir; komut ikamesi/çözülemeyen değişken → None.
    `~`, `$HOME`, `${HOME}` açılır; göreli yol bilinen çalışma dizinine göre çözülür. Etiket ev dizinini `~` yapar."""
    w = word
    if w.startswith("file://"):
        w = w[len("file://"):]
    if not w or "$(" in w or "`" in w:
        return None
    home = _home()
    for pre in ("$HOME", "${HOME}", "~"):
        if w == pre or w.startswith(pre + "/"):
            w = home + w[len(pre):]
            break
    if "$" in w:
        tail = w.rsplit("/", 1)[-1]
        return ((tail,), tail) if tail and "$" not in tail else None
    p = w if os.path.isabs(w) or cwd is None else os.path.join(cwd, w)
    p = os.path.normpath(p).replace("\\", "/")
    parts = tuple(x for x in p.split("/") if x)
    if not parts:
        return None
    label = p
    if p == home or p.startswith(home.rstrip("/") + "/"):
        label = "~" + p[len(home.rstrip("/")):]
    elif not os.path.isabs(w):
        label = os.path.normpath(w).replace("\\", "/")
    return parts, label


def _sir_mi(parts: tuple[str, ...], dizin_olur: bool) -> bool:
    """Yol bir sır dosyası (ya da `dizin_olur` ise sır dizini) mı? Açık anahtar (`*.pub`) ve örnek `.env` değildir."""
    name = parts[-1]
    low = name.lower()
    if low.endswith(".pub"):
        return False

    def under(*seq: str) -> tuple[str, ...] | None:
        n = len(seq)
        for k in range(len(parts) - n, -1, -1):
            if parts[k:k + n] == seq:
                return parts[k + n:]
        return None

    if parts == ("etc", "bellek-uzak-onay.json"):  # S-141: uzak onay PIN türevi
        return True
    sub = under(".ssh")
    if sub is not None:
        return dizin_olur if not sub else sub[-1] not in _SSH_GUVENLI
    sub = under(".gnupg")
    if sub is not None:
        return dizin_olur if not sub else not low.endswith(".conf")
    sub = under(".aws")
    if sub is not None:
        return dizin_olur if not sub else (name == "credentials" or "cache" in sub)
    for seq, files in (((".config", "gh"), ("hosts.yml",)),
                       ((".config", "gcloud"), ("credentials.db", "access_tokens.db",
                                                "application_default_credentials.json")),
                       ((".kube",), ("config",)), ((".docker",), ("config.json",)),
                       ((".codex",), ("auth.json",)), ((".gemini",), ("oauth_creds.json",)),
                       ((".config", "github-copilot"), ("hosts.json", "apps.json")),
                       ((".bellek",), ("serve-token",)), ((".config", "bellek"), ("uzak-onay.json",))):
        sub = under(*seq)
        if sub is not None:
            if not sub:
                return dizin_olur
            if name in files or (seq == (".config", "gcloud") and "legacy_credentials" in sub):
                return True
    if name == "auth.json" and "opencode" in parts:
        return True
    if name in (".credentials.json", ".netrc", "_netrc", ".git-credentials", ".pgpass") or name in _ANAHTAR_ADI:
        return True
    if name in (".npmrc", ".pypirc"):
        home = tuple(x for x in _home().replace("\\", "/").split("/") if x)
        return parts[:-1] == home
    if low == ".env" or (low.startswith(".env") and any(ch in low for ch in "*?[")):
        return True
    if low.startswith(".env."):
        rest = low[5:]
        return rest not in _ENV_GUVENLI and not rest.endswith((".example", ".sample", ".template", ".dist"))
    stem, dot, ext = low.rpartition(".")
    if dot and ext in ("pem", "key"):
        toks = set(re.split(r"[-_.]+", stem))
        return not (toks & _ACIK_SERTIFIKA)
    return bool(dot) and ext in ("p12", "pfx", "jks", "keystore")


def _sir_label(word: str, cwd: str | None, dizin_olur: bool = False) -> str | None:
    got = _sir_parts(word, cwd)
    if got is None:
        return None
    return got[1] if _sir_mi(got[0], dizin_olur) else None


def secret_access(script: str, cwd: str) -> list[dict]:
    """Betiğin sır dosyalarına erişimi: `[{"sinif": "sir_okuma", "neden": okuma|kopyalama|sizdirma, "yol": etiket}]`.
    Sıra korunur, tekrar yok. Ayrıştırılamayan parça sessizce atlanır (gölge sezgi; asla istisna yükseltmez)."""
    out: list[tuple[str, str]] = []
    try:
        _sir_script(script or "", cwd, out, 0)
    except Exception:  # noqa: BLE001 — en iyi çaba: ayrıştırma hatası bulgu üretmez
        pass
    return [{"sinif": "sir_okuma", "neden": n, "yol": y} for n, y in dict.fromkeys(out)]


def _sir_script(script: str, cwd: str | None, out: list, depth: int) -> str | None:
    if depth > _MAX_DEPTH or not script:
        return cwd
    lines, _bodies = _strip_heredocs(script.replace("\\\n", " "))
    for line in lines:
        cwd = _sir_line(line, cwd, out, depth)
    return cwd


def _sir_pipelines(tokens: list[str]) -> list[list[list[str]]]:
    """Belirteçleri boru hatlarına (`;`, `&&`, `||`, `&` ayırır) ve bölümlere (`|` ayırır) böler."""
    pipes, segs, cur = [], [], []
    for t in tokens:
        if t and set(t) <= _OPS and not _REDIR.match(t) and t not in ("<", "<<", "<<<", "<<-", "<>"):
            if cur:
                segs.append(cur)
            cur = []
            if t not in ("|", "|&") and segs:
                pipes.append(segs)
                segs = []
        else:
            cur.append(t)
    if cur:
        segs.append(cur)
    if segs:
        pipes.append(segs)
    return pipes


def _sir_line(line: str, cwd: str | None, out: list, depth: int) -> str | None:
    pipes = _sir_pipelines(_tokens(line))
    # Ters tırnak ikameleri shlex'te sözcüklere bölünür; satır düzeyinde taranır ve satırın tamamına bağlanır.
    back = [b for _a, b in _SUBST.findall(line) if b.strip()]
    line_found: list = []
    for inner in back:
        _sir_script(inner, cwd, line_found, depth + 1)
    line_net = False
    for segs in pipes:
        found: list = []
        net = False
        for seg in segs:
            for w in seg:
                if "$(" in w:
                    for inner in _substitutions(w):
                        _sir_script(inner, cwd, found, depth + 1)
            cwd, is_net = _sir_segment(seg, cwd, found, depth)
            net = net or is_net
        line_net = line_net or net
        if found and net:
            found = [("sizdirma", y) for _n, y in found]
        out.extend(found)
    if line_found:
        out.extend(("sizdirma", y) if line_net else (n, y) for n, y in line_found)
    return cwd


def _sir_segment(seg: list[str], cwd: str | None, out: list, depth: int) -> tuple[str | None, bool]:
    """Tek basit komut → (yeni çalışma dizini, ağ komutu mu). Bulgular `out`'a (neden, yol) olarak eklenir."""
    words, infile, i = [], [], 0
    while i < len(seg):
        t = seg[i]
        if t in ("<", "<>"):
            if i + 1 < len(seg):
                infile.append(seg[i + 1])
            i += 2
            continue
        if _REDIR.match(t) or t in ("<<", "<<<", "<<-"):
            i += 2
            continue
        words.append(t)
        i += 1
    w = _unwrap(words)
    if not w:
        return cwd, False
    name, args = _cmd(w[0]), w[1:]
    if name in ("cd", "pushd"):
        dest = next((a for a in args if not a.startswith("-")), "~")
        got = _sir_parts(dest, cwd)
        new = None if got is None else "/" + "/".join(got[0])
        return new, False
    net = name in SIR_AG and not (name == "rsync")
    for f in infile:
        y = _sir_label(f, cwd)
        if y:
            out.append(("sizdirma" if net else "okuma", y))
    if name in SHELLS:
        code = _flag_value(args, "c")
        if code is not None:
            sub: list = []
            _sir_script(code, cwd, sub, depth + 1)
            out.extend(sub)
        return cwd, net
    if name == "eval":
        _sir_script(" ".join(args), cwd, out, depth + 1)
        return cwd, net
    if name in INTERPRETERS or name.startswith("python"):
        code = _flag_value(args, "c") if name.startswith("python") else (_flag_value(args, "e") or _flag_value(args, "r"))
        for _q, lit in _STR.findall(code or ""):
            y = _sir_label(lit, cwd)
            if y:
                out.append(("okuma", y))
        return cwd, net
    if name in ("gpg", "gpg2") and any(a.startswith(("--export-secret-keys", "--export-secret-subkeys")) for a in args):
        out.append(("okuma", "~/.gnupg"))
        return cwd, net
    if name == "find":
        roots = []
        for a in args:
            if a.startswith(("-", "(", "!")):
                break
            roots.append(a)
        for k, a in enumerate(args):
            if a in ("-exec", "-execdir", "-ok", "-okdir") and k + 1 < len(args):
                ex = _cmd(args[k + 1])
                if ex in SIR_OKUYUCU or ex in SIR_AG:
                    for r in roots:
                        y = _sir_label(r, cwd, dizin_olur=True)
                        if y:
                            out.append(("sizdirma" if ex in SIR_AG else "okuma", y))
        return cwd, net
    if name in SIR_OKUYUCU:
        _sir_reader(name, args, cwd, out)
        return cwd, net
    if name in SIR_KOPYA:
        return cwd, _sir_copy(name, args, cwd, out)
    if name in SIR_AG:
        _sir_net(name, args, cwd, out)
    return cwd, net


def _sir_reader(name: str, args: list[str], cwd: str | None, out: list) -> None:
    opts = [a for a in args if a.startswith("-") and a != "-"]
    if name in ("grep", "egrep", "fgrep", "rg", "ag"):
        for o in opts:
            if o in ("--quiet", "--silent", "--count", "--files-with-matches", "--files-without-match") or (
                    not o.startswith("--") and set(o[1:]) & _GREP_SESSIZ):
                return
    dizin = name in ("rg", "ag") or any(o in ("-r", "-R", "--recursive") or (not o.startswith("--") and set(o[1:]) & set("rR"))
                                        for o in opts if name in ("grep", "egrep", "fgrep"))
    words = []
    for a in args:
        if a.startswith("--") and "=" in a:
            words.append(a.split("=", 1)[1])
        elif name == "dd" and a.startswith("if="):
            words.append(a[3:])
        elif not a.startswith("-"):
            words.append(a)
    plain = [a for a in args if not a.startswith("-")]
    has_prog = any(o in ("-e", "-f", "--regexp", "--file") or o.startswith(("--regexp=", "--file=")) for o in opts)
    if name in ("grep", "egrep", "fgrep", "rg", "ag", "awk", "gawk", "mawk", "sed") and not has_prog and plain:
        words.remove(plain[0])  # desen / program sözcüğü yol değildir
    for a in words:
        y = _sir_label(a, cwd, dizin_olur=dizin)
        if y:
            out.append(("okuma", y))


def _sir_remote(word: str) -> bool:
    return bool(re.match(r"^[^/\s:]+:", word)) and not re.match(r"^[A-Za-z]:[\\/]", word)


def _sir_values(args: list[str], name: str) -> tuple[list[str], list[str]]:
    """(seçenek dışı sözcükler, yükleme seçeneği değerleri); atlanacak seçeneklerin değerleri atılır."""
    atla = _SIR_ATLA_SSH if name in ("ssh", "scp", "sftp", "rsync") else _SIR_ATLA
    plain, upload, k = [], [], 0
    while k < len(args):
        a = args[k]
        key = a.split("=", 1)[0]
        if a in atla or a in _SIR_YUKLE:
            if a in _SIR_YUKLE and k + 1 < len(args):
                upload.append(args[k + 1])
            k += 2
            continue
        if key in _SIR_YUKLE and "=" in a:
            upload.append(a.split("=", 1)[1])
        elif name == "curl" and a.startswith("-T") and len(a) > 2:
            upload.append(a[2:])
        elif not a.startswith("-") or a == "-":
            plain.append(a)
        elif "=" in a and key not in atla:
            plain.append(a.split("=", 1)[1])
        k += 1
    return plain, upload


def _sir_copy(name: str, args: list[str], cwd: str | None, out: list) -> bool:
    """Kopyalayıcı: kaynaklar sır ise `kopyalama`; uzak hedefe (`rsync … host:`) giden `sizdirma`. Dönüş: ağ mı."""
    if name in ("tar", "bsdtar"):
        letters, _dirs, _cmds = _tar_scan(args)
        if not (letters & set("cru") or any(a in ("--create", "--append", "--update") for a in args)):
            return False
        srcs, k, first = [], 0, True
        while k < len(args):
            a = args[k]
            if first and a and not a.startswith("-"):
                k += 1 + sum(ch in _TAR_ARGOPT for ch in a)
                first = False
                continue
            first = False
            if a.startswith("--"):
                k += 2 if a in ("--directory", "--file", "--exclude") else 1
                continue
            if a.startswith("-") and a != "-":
                j = next((j for j, ch in enumerate(a[1:], 1) if ch in _TAR_ARGOPT), None)
                k += 2 if j is not None and j == len(a) - 1 else 1
                continue
            srcs.append(a)
            k += 1
    elif name in ("zip", "7z", "7za"):
        plain = [a for a in args if not a.startswith("-")]
        if name != "zip":
            plain = plain[1:] if plain and plain[0] in ("a", "u") else []
        srcs = plain[1:]
    else:
        plain, _up = _sir_values(args, name)
        tdir = _opt_value(args, ("-t", "--target-directory"))
        if tdir is not None:
            srcs = [a for a in plain if a != tdir]
        else:
            srcs = plain[:-1]
        if name == "rsync" and plain and _sir_remote(plain[-1]):
            for s in srcs:
                y = None if _sir_remote(s) else _sir_label(s, cwd, dizin_olur=True)
                if y:
                    out.append(("sizdirma", y))
            return True
    for s in srcs:
        y = None if _sir_remote(s) else _sir_label(s, cwd, dizin_olur=True)
        if y:
            out.append(("kopyalama", y))
    return False


def _sir_net(name: str, args: list[str], cwd: str | None, out: list) -> None:
    """Ağ komutunun doğrudan gönderdiği dosyalar: `@dosya`, `alan=@dosya`, `alan=<dosya`, `-T`/`--post-file`,
    `scp`/`sftp` yerel kaynakları, `gh gist create`, bulut CLI'lerinin yerel yolları. `ssh` argümanları uzak komuttur."""
    plain, upload = _sir_values(args, name)
    cands = list(upload)
    if name == "scp":
        cands += [a for a in plain[:-1] if not _sir_remote(a)]
    elif name == "gh":
        if len(plain) >= 2 and plain[0] == "gist" and plain[1] in ("create", "new"):
            cands += plain[2:]
    elif name in ("aws", "gsutil", "rclone", "s3cmd"):
        cands += [a for a in plain if not _sir_remote(a) and "://" not in a]
    for a in plain + [x for x in args if x.startswith("-") and "=" in x]:
        for m in re.finditer(r"(?:^|[=:])[@<](.+)$", a):
            cands.append(m.group(1))
        if a.startswith("file://"):
            cands.append(a)
    if name == "ssh":
        cands = []
    for c in cands:
        y = _sir_label(c, cwd, dizin_olur=name in ("scp", "rclone", "aws", "gsutil", "s3cmd"))
        if y:
            out.append(("sizdirma", y))


# ---------------------------------------------------------------- etkiler: yıkıcı silme / dışa gönderim / ödeme
#
# G-02 (`GUVENLIK-DENETIM-2026-12-09` (v0.104.1 git geçmişinde)): politikanın `destructive`, `external_comm`, `payment` eksenleri kabuk
# kapısının canlı yolunda hiç sorulmuyordu. Bu bölüm KARAR VERMEYEN üç sezgi sağlar; gölge sınıfları (`golge`:
# `yikici_silme`, `disari_gonderim`, `odeme`) onları çağırır ve eksen kararını (`gate.decide`) orada sorar.
#   yikici_silme    : vault DIŞINDA geri dönüşsüz silme (`rm -r`, `shred`, `find -delete`, aygıt yazma). Vault içi silme
#                     yazma kapısının işidir; geçici dizinler ve çalışma dizininin altındaki hedefler (`rm -rf build`)
#                     sıradan iş sayılır (gürültü): yalnız dışına taşan, çözülemeyen ya da ev/kök hedefler işaretlenir.
#   disari_gonderim : vault içindeki VAR OLAN bir yolun içeriğinin ağa gönderimi (`@dosya`, `-T`, boru hattı, `scp`,
#                     `rsync host:`, `nc`). Sır dosyası `sir_okuma` sınıfının alanıdır (çift sayım yok); satır içi veri
#                     (`-d '{"a":1}'`) ve yerel adres (localhost) işaretlenmez.
#   odeme           : ödeme/hesap harcaması: `stripe … create`, `cast send`, `aws … purchase-…`, ödeme sağlayıcısı API'sine
#                     yazan istek.
# Bilinçli sınırlar (en iyi çaba, sandbox değil): değişkenle kurulan yol, betik dosyası, ara dosya aracılığıyla iki
# adımlı gönderim (`cp notes/a /tmp/x; curl -T /tmp/x`), `xargs` girdisi görülmez. Bulgu yalnız sınıf, neden ve yol
# ADINI taşır; içerik hiçbir zaman.

_FX_HTTP = frozenset({"curl", "wget", "http", "https", "xh", "httpie"})
_FX_STDIN_NET = frozenset({"nc", "ncat", "netcat", "socat", "telnet"})
_FX_BULUT = frozenset({"aws", "gsutil", "rclone", "s3cmd"})
_FX_VERI = frozenset({"-d", "--data", "--data-binary", "--data-raw", "--data-urlencode", "--json", "-F", "--form",
                      "--form-string", "--post-data", "--body-data"})
_FX_DOSYA = frozenset({"-T", "--upload-file", "--post-file", "--body-file"})
_FX_YEREL = re.compile(r"^[a-z][a-z0-9+.-]*://(?:[^/@]*@)?(localhost|127(?:\.\d+){3}|\[::1\]|::1)(?:[:/?#]|$)", re.I)
_FX_ODEME_HOST = re.compile(
    r"(?:^|//|@)(?:api\.stripe\.com|checkout\.stripe\.com|api(?:-m)?\.(?:sandbox\.)?paypal\.com|"
    r"api\.(?:sandbox\.)?braintreegateway\.com|connect\.squareup\.com|[a-z0-9-]+\.adyen\.com|api\.mollie\.com|"
    r"api\.razorpay\.com|api\.iyzipay\.com|api\.coinbase\.com|api\.binance\.com)(?:[:/?#]|$)", re.I)
_FX_ODEME_STRIPE = frozenset({"charges", "payment_intents", "refunds", "payouts", "transfers", "invoices",
                              "subscriptions", "checkout"})
_FX_ODEME_FIIL = frozenset({"create", "confirm", "capture", "pay", "cancel"})
_FX_IKAME = "$__IKAME__"
_FX_TMP = ("/tmp", "/var/tmp", "/dev/shm")
# Yeniden üretilebilen klasör adları (derleme çıktısı, bağımlılık, önbellek).
URETILEN = frozenset({"node_modules", "__pycache__", "build", "dist", "target", ".venv", "venv", ".pytest_cache",
                      ".mypy_cache", ".ruff_cache", ".cache", ".tox", ".next", ".turbo", "coverage", "htmlcov", ".eggs",
                      ".gradle", "tmp", "temp"})
# `find … | while read f` / `xargs` ile süzülmüş ad: kökün altında bir yer. Kök proje klasörünün kendisiyse sıradan
# temizliktir, değilse kökün kendisi silinmiş sayılır (`_fx_cikis_hedefi`).
# `_FX_GENIS`: süzgeç dar değil; ardına ne eklenirse eklensin kökün kendisi silinmiş sayılır.
_FX_SUZULEN, _FX_GENIS = "__bellek_suzulen__", "__bellek_genis__"
_FX_PAR = ("__PAR_AC__", "__PAR_KAPA__")


def uretilen_alti(p: str, kok: str) -> bool:
    """`p`, `kok` altında yeniden üretilebilen bir klasörün (`build`, `node_modules`…) kendisi ya da içi mi? Arada bir git
    deposu varsa orası üretilmiş sayılmaz (`~/build/proje/src`)."""
    bag = os.path.relpath(p, kok).split("/")
    ilk = next((i for i, x in enumerate(bag) if x in URETILEN), None)
    if ilk is None or ".." in bag:
        return False
    return not any(os.path.lexists(os.path.join(kok, *bag[:i + 1], ".git")) for i in range(ilk, len(bag)))


def effects(script: str, cwd: str, vault: Path | None = None) -> list[dict]:
    """Betiğin etkileri: `[{"sinif": yikici_silme|disari_gonderim|odeme, "neden": …, "yol": etiket}]`. Sıra korunur,
    tekrar yok. Ayrıştırılamayan parça sessizce atlanır (gölge sezgi; asla istisna yükseltmez)."""
    out: list[tuple[str, ...]] = []
    try:
        for s in _degisken_ac(_PWD_IKAME.sub("$PWD", script or ""), cwd):
            _fx_script(s, cwd, vault, out, 0)
    except Exception:  # noqa: BLE001 — en iyi çaba: ayrıştırma hatası bulgu üretmez
        pass
    return [{"sinif": b[0], "neden": b[1], "yol": b[2], **({"tam": b[3]} if len(b) > 3 else {})} for b in dict.fromkeys(out)]


_FX_ATAMA = re.compile(r"""(?:^|[;&|({\n]|\b(?:then|do|else|export|local|readonly)\b)[ \t]*([A-Za-z_]\w*)="""
                       r"""("(?:\\.|[^"\\])*"|'[^']*'|\$\([^()]*\)|[^\s;&|<>()"'`]*)""")
_PWD_IKAME = re.compile(r"\$\(\s*pwd\s*\)|`\s*pwd\s*`")
_FX_MKTEMP = re.compile(r"\$\(\s*mktemp((?:\s+[^\s$`|;&<>()]+)*)\s*\)")
_FX_BUL_OKU = re.compile(r"\bfind[ \t]+([^|;&\n]*)\|[ \t]*while[ \t]+(?:IFS=\S*[ \t]+)?read\b([^;&|\n]*)")
_FX_DONGU = re.compile(r"\bfor[ \t]+([A-Za-z_]\w*)[ \t]+in[ \t]+([^;\n]*)")
_FX_OKUMA = re.compile(r"\b(?:read|mapfile|readarray|printf[ \t]+-v)\b([^;&|\n]*)")
_FX_DEG = re.compile(r"\$(?:\{([A-Za-z_]\w*)\}|([A-Za-z_]\w*))")


def _mktemp_yolu(args: str) -> str:
    """`mktemp` her zaman YENİ bir ad üretir: yol şablonun (ya da `-p`) dizininde, var olmayan bir addır."""
    w = args.split()
    dizin = next((x.split("=", 1)[1] for x in w if x.startswith("--tmpdir=")), None)
    if dizin is None and "-p" in w[:-1]:
        dizin = w[w.index("-p") + 1]
    sablon = next((x for x in w if "/" in x and not x.startswith("-") and x != dizin), None)
    if sablon and not dizin:
        dizin = sablon.rsplit("/", 1)[0] or "/"
    return (dizin or "/tmp").rstrip("/") + "/mktemp"


def _degisken_ac(script: str, cwd: str | None = None) -> list[str]:
    """Betikte atanan değişkenlerle kurulan yolları açar (`P=/tmp/x; rm -rf "$P/a"`): 14 gölge eşleşmesinin çoğu buydu.
    Aynı ada birden çok değer (atama, `for x in a b`) verildiyse her değer için ayrı betik döner (hepsi denetlenir);
    değeri çözülemeyen ad açılmaz ve hedef çözülemeyen kalır."""
    if "$" not in script:
        return [script]
    deger: dict[str, list[str]] = {}
    okunan = [w for m in _FX_OKUMA.finditer(script) for w in re.findall(r"[A-Za-z_]\w*", m.group(1))]
    bozuk = set(okunan)
    for m in _FX_BUL_OKU.finditer(script):  # `find KÖK … | while read f`: `$f` KÖK'ün altıdır
        adlar = re.findall(r"(?<![-\w])[A-Za-z_]\w*", m[2])
        if len(adlar) == 1 and okunan.count(adlar[0]) == 1:
            args = _tokens(_parantez(m[1]))
            kokler = _find_kokleri(args)
            if not any(re.search(r"[$`]", k) for k in kokler):
                bozuk.discard(adlar[0])
                deger[adlar[0]] = [k.rstrip("/") + "/" + (_FX_SUZULEN if _find_dar(args) else _FX_GENIS) for k in kokler]

    def ekle(ad: str, ham: str, son: int = 0) -> None:
        if ham[:1] == "'":
            v = ham[1:-1]
        else:
            v = ham[1:-1] if ham[:1] == '"' else ham
            mk = _FX_MKTEMP.fullmatch(v)
            if mk:
                v = _mktemp_yolu(mk[1])
            v = _FX_DEG.sub(lambda m: deger[m[1] or m[2]][0] if len(deger.get(m[1] or m[2], ())) == 1
                            and (m[1] or m[2]) not in bozuk else m[0], v)
            # `$PWD` yalnız betik sonradan dizin değiştirmiyorsa atandığı andaki dizindir.
            pwd = "" if re.search(r"\b(?:cd|pushd|popd)\b", script[son:]) else r"|PWD\b|\{PWD\}"
            if re.search(r"\$(?!HOME\b|\{HOME\}%s)|`" % pwd, v):
                bozuk.add(ad)
                return
        if v not in deger.setdefault(ad, []):
            deger[ad].append(v)
    for m in sorted([*_FX_ATAMA.finditer(script), *_FX_DONGU.finditer(script)], key=lambda m: m.start()):
        if m.re is _FX_DONGU:
            for w in _tokens(m[2]):
                ekle(m[1], "'" + w + "'" if not re.search(r"[$`]", w) else w, m.end())
        else:
            ekle(m[1], m[2], m.end())
    for ad in bozuk:
        deger.pop(ad, None)
    betikler = [script]
    for ad, ds in deger.items():
        if not re.search(r"\$(?:\{%s\}|%s\b)" % (ad, ad), script):
            continue
        if len(betikler) * len(ds) > 64:
            break  # açılmayan ad çözülemeyen kalır (onay ister)
        betikler = [re.sub(r"\$(?:\{%s\}|%s\b)" % (ad, ad), lambda _m, d=d: d, b) for b in betikler for d in ds]
    return betikler


def _fx_script(script: str, cwd: str | None, vault, out: list, depth: int) -> str | None:
    if depth > _MAX_DEPTH or not script:
        return cwd
    lines, bodies = _strip_heredocs(script.replace("\\\n", " "))
    for i, line in enumerate(lines):
        cwd = _fx_line(line, cwd, vault, out, depth, bodies.get(i, []))
    return cwd


_FX_KOD_SIL = re.compile(r"\b(rmSync|rm(?=\s*\([^;]*recursive)|rmdirSync|rimraf(?:\.sync)?|remove_tree|rmtree|rm_rf|rm_r|remove_entry_secure)\b[\s(]*"
                         r"(?:(['\"])((?:\\.|(?!\2).)*)\2)?")
_FX_KOD_KABUK = re.compile(r"\b(?:execSync|exec|system|spawnSync|shell_exec|passthru)\b[\s(]*(['\"`])((?:\\.|(?!\1).)*)\1")


def _fx_kod(name: str, kod: str, cwd: str | None, vault, out: list, depth: int) -> None:
    """Yorumlayıcı kodunun özyinelemeli silmeleri: `shutil.rmtree`, `fs.rmSync`, `FileUtils.rm_rf` ve alt süreçte `rm -r`."""
    if not kod or depth > _MAX_DEPTH:
        return
    s = pykod.incele(kod) if name.startswith(("python", "pypy")) else None
    if s is None:
        for m in _FX_KOD_SIL.finditer(kod):
            if m[1] in ("rmSync", "rmdirSync") and "recursive" not in kod:
                continue
            _fx_cikis_hedefi(m[3] if m[2] else "$" + m[1], cwd, vault, out, "geri_donussuz_silme")
        for m in _FX_KOD_KABUK.finditer(kod):
            _fx_script(m[2], cwd, vault, out, depth + 1)
        return
    for y in s.silinen:
        _fx_cikis_hedefi("$rmtree" if y is None or (s.dizinler and not y.startswith(("/", "~"))) else y, cwd, vault, out,
                         "geri_donussuz_silme", True)
    for words, d in s.argvler:
        _fx_script(shlex.join(words), d or cwd, vault, out, depth + 1)
    for metin, d in s.betikler:
        _fx_script(metin, d or cwd, vault, out, depth + 1)
    for k in s.kodlar:
        _fx_kod(name, k, cwd, vault, out, depth + 1)


def _parantez(line: str) -> str:
    """`find \\( … \\)` / `'(' … ')'`: kaçışlı parantez sözcüktür, alt kabuk ayracı değil."""
    for ch, ad in zip("()", _FX_PAR):
        line = re.sub(r"(?<=\s)(?:\\\%s|'\%s'|\"\%s\")(?=\s|$)" % (ch, ch, ch), ad, line)
    return line


def _fx_split(seg: list[str]) -> tuple[list[str], list[str]]:
    words, infile, i = [], [], 0
    while i < len(seg):
        t = seg[i]
        if t in ("<", "<>"):
            if i + 1 < len(seg):
                infile.append(seg[i + 1])
            i += 2
            continue
        if _REDIR.match(t) or t in ("<<", "<<<", "<<-"):
            i += 2
            continue
        words.append(t)
        i += 1
    return words, infile


_SSH_DEGERLI = frozenset("BbcDEeFIiJLlmOopQRSWw")


def _fx_ssh(args: list[str], bodies: list[str], out: list, depth: int) -> None:
    """`ssh makine '…'`: uzaktaki özyinelemeli silme ve aygıt yazımı. Uzak dosya sistemi görülmez: `/tmp` altı dışında
    her hedef geri alınamaz sayılır (S-157)."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if len(args[i]) == 2 and args[i][1] in _SSH_DEGERLI else 1
    if i >= len(args):
        return
    for betik in (" ".join(args[i + 1:]), *bodies):
        ic: list[tuple[str, ...]] = []
        _fx_script(betik, "/", None, ic, depth + 1)
        out += [("yikici_silme", "uzak_silme", gate_label(f"{args[i]}: {b[2]}")) for b in ic if b[0] == "yikici_silme"]


def _fx_line(line: str, cwd: str | None, vault, out: list, depth: int, bodies: list[str] = ()) -> str | None:
    # `$(…)` ve ters tırnak içleri: kendi etkileri taranır, içerdikleri sözcükler satırın "okunan" havuzuna girer
    # (`echo $(cat notes/a.md) | curl -d @- …`).
    inner_words: list[str] = []
    for a, b in _SUBST.findall(line):
        inner = a or b
        if inner.strip():
            _fx_script(inner, cwd, vault, out, depth + 1)
            inner_words += [w for w in _tokens(inner) if w and not w.startswith("-")]
    # İkame yer tutucuya iner: `P=$(cat y); rm -rf ~/x` satırında ayrıştırıcı ikameden sonrasını tek sözcük sanıyordu.
    line = _parantez(_SUBST.sub(_FX_IKAME, line))
    for segs in _sir_pipelines(_tokens(line)):
        parsed: list[tuple[str, list[str], list[str]]] = []
        for seg in segs:
            words, infile = _fx_split(seg)
            w = _unwrap(words)
            if not w:
                parsed.append(("", [], infile))
                continue
            name, args = _cmd(w[0]), w[1:]
            if name in ("cd", "pushd"):
                dest = next((a for a in args if not a.startswith("-")), "~")
                yol = dest if dest.startswith(("/", "~", "$")) else os.path.join(cwd or "", dest)
                m = re.search(f"/(?:{_FX_SUZULEN}|{_FX_GENIS})", yol)
                if m and ".." in yol[m.end():].split("/"):  # `cd "$d/.."`: kökün altı ya da üstü, hangisi bilinmez
                    dest = (yol[:m.start()] or "/").rstrip("/") + "/" + _FX_GENIS
                got = _sir_parts(dest, cwd)
                cwd = None if got is None else "/" + "/".join(got[0])
                parsed.append((name, args, infile))
                continue
            if name == "ssh":
                _fx_ssh(args, bodies, out, depth)
            if name in SHELLS:
                code = _flag_value(args, "c")
                if code is not None:
                    _fx_script(code, cwd, vault, out, depth + 1)
                else:
                    onceki = parsed[-1] if parsed else ("", [], [])
                    for b in [*bodies, *([" ".join(onceki[1])] if onceki[0] in ("echo", "printf") else [])]:
                        _fx_script(b, cwd, vault, out, depth + 1)
            elif name in INTERPRETERS or re.fullmatch(r"python\d(\.\d+)?", name):
                kod = _flag_value(args, "c" if name.startswith(("python", "pypy")) else "e")
                for b in [*([kod] if kod is not None else []), *bodies]:
                    _fx_kod(name, b, cwd, vault, out, depth + 1)
            elif name == "eval":
                _fx_script(" ".join(args), cwd, vault, out, depth + 1)
            parsed.append((name, args, infile))
        for idx, (name, args, infile) in enumerate(parsed):
            if not name:
                continue
            if name == "xargs":
                _fx_xargs(args, parsed[:idx], cwd, vault, out, depth)
            _fx_destroy(name, args, cwd, vault, out)
            _fx_payment(name, args, out)
            _fx_yayin(name, args, out)
            upstream = [x for _n, a, inf in parsed[:idx] for x in (*a, *inf) if x and not x.startswith("-")]
            _fx_exfil(name, args, infile, upstream + inner_words, cwd, vault, out)
            _fx_veritabani(name, args, [*upstream, *bodies], cwd, vault, out)
    return cwd


def _fx_in_vault(word: str, cwd: str | None, vault) -> str | None:
    """Sözcük vault İÇİNDE var olan (ya da glob'u eşleşen) bir yol mu? Etiketi ya da None. Sır dosyası `sir_okuma`nın
    alanıdır: burada sayılmaz. Göreli yol yalnız çalışma dizini biliniyorsa çözülür."""
    if vault is None or not word or word == "-" or word.startswith("-"):
        return None
    got = _sir_parts(word, cwd)
    if got is None or _sir_mi(got[0], True):
        return None
    p = "/" + "/".join(got[0])
    if cwd is None and not os.path.isabs(word):
        return None
    try:
        rv = Path(vault).resolve()
        p = re.split(f"/(?:{_FX_SUZULEN}|{_FX_GENIS})", p)[0]
        hit = [p] if os.path.lexists(p) else (glob.glob(p)[:1] if any(ch in p for ch in "*?[") else [])
        if not hit:
            return None
        Path(os.path.realpath(hit[0])).relative_to(rv)
    except (OSError, ValueError):
        return None
    return got[1]


def _fx_net_sources(name: str, args: list[str], infile: list[str]) -> tuple[bool, list[str]] | None:
    """Ağa VERİ GÖNDEREN komut → (stdin'den/ikameden besleniyor mu, açık dosya kaynakları); göndermiyorsa None.
    Satır içi veri (`-d '{"a":1}'`) gönderim sayılmaz: kaynak dosya ya da boru/ikame gerekir."""
    stdin, srcs = False, []
    if name in _FX_HTTP:
        urls = [a for a in args if re.match(r"^[a-z][a-z0-9+.-]*://", a, re.I)]
        if urls and all(_FX_YEREL.match(u) for u in urls):
            return None
        k = 0
        while k < len(args):
            a = args[k]
            key, eq, val = a.partition("=")
            flag, v = None, None
            if a in _FX_VERI or a in _FX_DOSYA:
                flag, v = a, (args[k + 1] if k + 1 < len(args) else "")
                k += 1
            elif eq and key.startswith("--") and (key in _FX_VERI or key in _FX_DOSYA):
                flag, v = key, val
            elif not a.startswith("--") and len(a) > 2 and a[:2] in ("-d", "-F", "-T"):
                flag, v = a[:2], a[2:]
            k += 1
            if flag is None:
                continue
            if "$(" in v or "`" in v or _FX_IKAME in v:
                stdin = True
                continue
            if flag in _FX_DOSYA:
                f = v
            elif flag in ("-F", "--form"):
                m = re.search(r"=[@<]([^;]*)", v)
                f = m.group(1) if m else ""
            elif flag == "--data-urlencode":
                m = re.match(r"^(?:[^=@]*@|[^=@]*=[@<])(.*)$", v)
                f = m.group(1) if m else ""
            else:
                f = v[1:] if v.startswith("@") else ""
            if f == "-":
                stdin = True
            elif f:
                srcs.append(f)
        if not (stdin or srcs):
            return None
    elif name in _FX_STDIN_NET:
        stdin = True
    elif name in ("scp", "sftp", "rsync"):
        plain, _up = _sir_values(args, name)
        if not plain or not _sir_remote(plain[-1]):
            return None
        srcs = [a for a in plain[:-1] if not _sir_remote(a)]
    elif name in _FX_BULUT:
        plain, _up = _sir_values(args, name)
        if not any("://" in a or _sir_remote(a) for a in plain):
            return None
        srcs = [a for a in plain if "://" not in a and not _sir_remote(a)]
    elif name == "gh":
        plain, _up = _sir_values(args, name)
        if len(plain) < 2 or plain[0] != "gist" or plain[1] not in ("create", "new"):
            return None
        srcs, stdin = plain[2:], True
    else:
        return None
    return stdin, srcs


def _fx_exfil(name: str, args: list[str], infile: list[str], pool: list[str], cwd, vault, out: list) -> None:
    got = _fx_net_sources(name, args, infile)
    if got is None or vault is None:
        return
    stdin, srcs = got
    cands = list(srcs)
    if stdin or infile:
        cands += list(infile) + list(pool)
    for c in cands:
        lab = _fx_in_vault(c, cwd, vault)
        if lab:
            out.append(("disari_gonderim", "vault_icerigi", lab))
            return


_FX_SUZGEC = frozenset({"grep", "egrep", "fgrep", "head", "tail", "sort", "uniq", "sed", "tr", "awk", "cut", "tac"})


def _fx_xargs(args: list[str], onceki: list, cwd: str | None, vault, out: list, depth: int) -> None:
    """`… | xargs rm -r`: hedefler boruyu besleyen komuttan gelir (`find` kökleri, `echo` sözcükleri); süzgeçler atlanır,
    başka kaynak çözülemeyen hedeftir."""
    ic = _unwrap(_drop_opts(args))
    if not ic:
        return
    yer = next((a[2:] or args[k + 1] for k, a in enumerate(args[:-1]) if a.startswith("-I")), "{}")
    kaynak = next(((n, a) for n, a, inf in reversed(onceki) if n not in _FX_SUZGEC or (n != "tr" and (inf or not onceki[0][0]))), None)
    if kaynak and kaynak[0] == "find":
        besle = _find_hedefleri(kaynak[1], cwd, vault)
        if _siler(ic):  # `-exec rm -f {} +` ile aynı iş: dosyalar tek tek de silinse kökün içi gider
            dosya_dosya = _cmd(ic[0]) == "rm" and not any(re.match(r"-\w*[rR]|--recursive", x) for x in ic[1:])
            for w in besle:
                got = _sir_parts(w, cwd)
                if dosya_dosya and got is not None and cwd and "/" + "/".join(got[0]) == os.path.normpath(cwd) \
                        and _proje_dizini(cwd) and _find_gitsiz(kaynak[1]):
                    continue  # proje dosyaları tek tek: `rm *.txt` ile aynı
                _fx_cikis_hedefi(w, cwd, vault, out, "geri_donussuz_silme", True)
            return
    elif kaynak and kaynak[0] == "git" and kaynak[1][:1] == ["ls-files"]:
        besle = ["./" + _FX_SUZULEN]  # yalnız çalışma dizininin altındaki yolları yazar
    elif kaynak and kaynak[0] == "ls" and cwd and _ls_dosyalari(kaynak[1], cwd):
        besle = _plain_args(kaynak[1])
    elif kaynak and kaynak[0] in ("echo", "printf"):
        besle = _plain_args(kaynak[1])
    else:
        besle = [_FX_IKAME]
    ad, a = _cmd(ic[0]), ic[1:]
    for w in besle:
        dolu = [x.replace(yer, w) for x in a] if any(yer in x for x in a) else [*a, w]
        if ad in SHELLS:
            kod = _sh_c(dolu, _Ctx(None))
            if kod is not None:
                _fx_script(kod, cwd, vault, out, depth + 1)
        else:
            _fx_destroy(ad, dolu, cwd, vault, out)


def _siler(ic: list[str]) -> bool:
    """`find -exec` / `xargs` ardındaki komut dosya siler mi (`rm -f {}`, `sh -c 'rm "$1"' _ {}`)?"""
    if not ic:
        return False
    ad = _cmd(ic[0])
    if ad in SHELLS:
        kod = re.sub(r"\bfor\s+(\w+)\s+do\b", r"for \1; do", _flag_value(ic[1:], "c") or "")
        ick = [w for w, _d in commands(kod, "/")]
        ick += [w for t in ick if t[0] == "trap" and len(t) > 1 for w, _d in commands(t[1], "/")]
        return any(_cmd(w[0]) in ("rm", "shred", "unlink") for w in ick)
    return ad in ("rm", "shred", "unlink")


def _find_gitsiz(args: list[str]) -> bool:
    """`find`in bulduğu dosyalar depo geçmişini bozmaz mı: `.git` açıkça dışarıda ya da yalnız boş dosyalar?"""
    if {"-o", "-or", ","} & set(args):
        return False
    return any(a == "-empty" and not (k and args[k - 1] in ("!", "-not")) for k, a in enumerate(args)) or any(a in ("-path", "-wholename") and k and args[k - 1] in ("!", "-not") and v.rstrip("/*") in ("./.git", "*/.git", ".git")
                                   and v.endswith("*") for k, (a, v) in enumerate(zip(args, args[1:])))


def _ls_dosyalari(args: list[str], cwd: str) -> bool:
    """`ls *.tmp`: yazdığı adlar argümanların kendisi mi (hiçbiri dizin değil)?"""
    plain = _plain_args(args)
    return bool(plain) and not any("$" in w or os.path.isdir(y) for w in plain
                                   for y in (glob.glob(os.path.join(cwd, os.path.expanduser(w))) or [""]))


def _find_kokleri(args: list[str]) -> list[str]:
    kok = []
    for a in args:
        if a in ("-H", "-L", "-P"):
            continue
        if a.startswith(("-", "(", "!")) or a in _FX_PAR:
            break
        kok.append(a)
    return kok or ["."]


# Depo geçmişinin dosya adları: bunlardan birine uyan süzgeç "dar" sayılmaz (`find . -name '*' -delete`).
_GIT_ADLARI = (".git", "HEAD", "config", "index", "refs", "objects", "heads", "main", "master", "packed-refs", "info", "hooks",
               "logs", "ab", "3f" * 19, "pack-" + "3f" * 20 + ".pack", "pack-" + "3f" * 20 + ".idx", "tags", "remotes",
               "origin", "pack", "stash", "exclude", "description", "ORIG_HEAD", "FETCH_HEAD", "COMMIT_EDITMSG", "pre-commit")


_FIND_EYLEM = frozenset({"-delete", "-exec", "-execdir", "-ok", "-okdir", "-print", "-print0", "-printf", "-ls", "-fprint",
                         "-fprint0", "-fprintf", "-fls", "-quit"})


def _find_dar(args: list[str]) -> bool:
    """`find` yalnız adı belli bir desene uyanları mı seçiyor (`-name '*.pyc'`) ve desen depo geçmişine uymuyor mu?
    Yalnız eylemden ÖNCEKİ koşullar süzer (`-delete -name x` her şeyi siler); `-o` ile ayrılan her dal kendi süzgecini
    taşımalı, parantezli grup bir koşuldur."""
    args = ["(" if a == _FX_PAR[0] else ")" if a == _FX_PAR[1] else a for a in args]
    ilk = next((i for i, a in enumerate(args) if a.startswith(("-", "(", "!"))), len(args))
    dallar = _find_dallari(args[ilk:])
    if dallar is None:
        return False
    eylemli = [d for d in dallar if any(a in _FIND_EYLEM for a in d)]
    return bool(dallar) and all(_find_dal_dar(d) for d in eylemli or dallar)


def _find_dallari(ifade: list[str]) -> list[list[str]] | None:
    """İfadeyi en dıştaki `-o` / `,` ile dallara böler; parantez dengesizse None."""
    dallar, derin = [[]], 0
    for a in ifade:
        derin += (a == "(") - (a == ")")
        if derin < 0:
            return None
        if derin == 0 and a in ("-o", "-or", ","):
            dallar.append([])
        else:
            dallar[-1].append(a)
    return dallar if derin == 0 else None


def _find_dal_dar(d: list[str]) -> bool:
    i = 0
    while i < len(d) and d[i] not in _FIND_EYLEM:
        a = d[i]
        degil = a in ("!", "-not")  # olumsuz koşul kümeyi yalnız küçültür, "dar" yapmaz
        if degil:
            i += 1
            a = d[i] if i < len(d) else ""
        if a == "(":
            derin, j = 1, i + 1
            while j < len(d) and derin:
                derin += (d[j] == "(") - (d[j] == ")")
                j += 1
            ic = d[i + 1:j - 1]
            if any(x in _FIND_EYLEM for x in ic):
                return False
            alt = _find_dallari(ic)
            if not degil and alt and all(_find_dal_dar(x) for x in alt):
                return True
            i = j
            continue
        v = d[i + 1] if i + 1 < len(d) else ""
        if not degil and a in ("-name", "-iname") and v and not any(fnmatch.fnmatchcase(g.lower(), v.lower()) for g in _GIT_ADLARI):
            return True
        if not degil and a in ("-path", "-ipath", "-wholename") and URETILEN & set(v.split("/")) and ".git" not in v.split("/"):
            return True  # yol deseni yalnız yeniden üretilebilen klasör adı taşıyorsa dardır (`*/logs/*` `.git/logs`a da uyar)
        i += 1
    return False


def _find_hedefleri(args: list[str], cwd: str | None, vault=None) -> list[str]:
    """Silen `find`in hedefleri: kökler; dar süzgeçli ve kökü proje klasörünün kendisi olan arama sıradan temizliktir."""
    out = []
    for k in _find_kokleri(args):
        got = _sir_parts(k, cwd)
        if got is not None and cwd and "/" + "/".join(got[0]) == os.path.normpath(cwd) and _find_dar(args) and _proje_dizini(cwd) \
                and not (vault is not None and _vault_ici(cwd, vault)):
            continue
        out.append(k)
    return out


def _proje_dizini(cwd: str) -> bool:
    """Çalışma dizini bir git deposunun içinde mi (ev dizininin kendisi ve üstü sayılmaz)?"""
    d, ev = os.path.normpath(cwd), os.path.normpath(_home())
    while d != "/" and d != ev and not ev.startswith(d + "/"):
        if os.path.lexists(os.path.join(d, ".git")):
            return True
        ust = os.path.dirname(d)
        if ust == d:
            break
        d = ust
    return False


def _suslu_ac(word: str) -> list[str]:
    """Kabuğun `{a,b}` açılımı (iç içe dahil, en çok 64)."""
    out, sira = [], [word]
    while sira and len(out) + len(sira) <= 64:
        w = sira.pop(0)
        w = re.sub(r"(?<!\$)\{[^{},]*\.\.[^{},]*\}", "*", w)  # `{1..9}` aralığı: desen olarak
        m = re.search(r"(?<!\$)\{([^{}]*,[^{}]*)\}", w)
        if not m:
            out.append(w)
            continue
        sira += [w[:m.start()] + p + w[m.end():] for p in m[1].split(",")]
    return out + [re.sub(r"(?<!\$)\{[^{}]*\}", "*", w) for w in sira]  # sığmayan açılım desene iner


def _fx_cikis_hedefi(word: str, cwd: str | None, vault, out: list, neden: str, turemis: bool = False) -> None:
    """Özyinelemeli silme hedefi. `turemis`: yol `find` döngüsünden ya da yorumlayıcı kodundan geldi; yazma kapısı onu
    görmez, vault içindeyse burada yakalanır."""
    if cwd:
        word = re.sub(r"\$(?:PWD\b|\{PWD\})", lambda _m: cwd, word)
    if cwd and re.search(f"{_FX_SUZULEN}|{_FX_GENIS}", cwd) and not word.startswith(("/", "~", "$")):
        word = os.path.join(cwd, word)
        cwd = re.split(f"/(?:{_FX_SUZULEN}|{_FX_GENIS})", cwd)[0] or "/"
    m = re.search(f"{_FX_SUZULEN}|{_FX_GENIS}", word)
    if m and _suslu_ac(word) != [word]:
        for w in _suslu_ac(word):
            _fx_cikis_hedefi(w, cwd, vault, out, neden, turemis)
        return
    if m:  # türetilmiş hedef: gerçek adı bilinmez, "öyle bir yol yok" diye serbest sayılmaz
        bas, kalan, turemis = word[:m.start()] or ".", word[m.end():].split("/"), True
        got = _sir_parts(bas, cwd)
        if ".git" in kalan or ".git" in bas.split("/"):
            out.append(("yikici_silme", "depo_silme", gate_label(bas.rstrip("/") + "/…/.git")))
            return
        if (m[0] == _FX_SUZULEN or kalan[-1] in URETILEN) and ".." not in kalan and got is not None and cwd and _proje_dizini(cwd) \
                and "/" + "/".join(got[0]) == os.path.normpath(cwd) and not (vault is not None and _vault_ici(cwd, vault)):
            return
        word = os.path.join(bas, "..") if ".." in kalan else bas
    acik = _suslu_ac(word)
    if acik != [word]:
        for w in acik:
            _fx_cikis_hedefi(w, cwd, vault, out, neden, turemis)
        return
    bas = re.sub(r"^\$(?:HOME|\{HOME\})(?=/|$)", "~", word)
    if "$" in bas or "`" in bas:  # çözülemeyen ad: yalnız önündeki sabit dizine göre karar verilir (`/tmp/x/$ad`)
        sabit = re.split(r"[$`]", bas)[0].rpartition("/")[0]
        got = _sir_parts(sabit, cwd) if sabit else None
        onek: list = [1]
        if got is not None:
            onek = []
            _fx_cikis_hedefi(sabit, cwd, vault, onek, neden, turemis)
        if onek:
            out.append(("yikici_silme", "cozulemeyen_hedef", gate_label(word.replace(_FX_IKAME, "$(…)"))))
        return
    got = _sir_parts(word, cwd)
    if got is None:
        out.append(("yikici_silme", "cozulemeyen_hedef", gate_label(word)))
        return
    parts, label = got
    for i, x in enumerate(parts):  # `.*`, `.??*`, `.g*`: depo geçmişine de uyan gizli desen
        if x.startswith(".") and re.search(r"[*?\[]", x) and fnmatch.fnmatchcase(".git", x):
            g = "/" + "/".join((*parts[:i], ".git"))
            if os.path.lexists(g):
                out.append(("yikici_silme", neden, label, g))
                return
    p = "/" + "/".join(parts)
    if vault is not None and _vault_ici(p, vault):
        if turemis:
            out.append(("yikici_silme", "vault_silme", label, p))
        return  # düz yazılmış yol yazma kapısının işi
    if any(p == t or p.startswith(t + "/") for t in (*_FX_TMP, tempfile_dir())):
        return
    if cwd and os.path.isabs(cwd):
        c = os.path.normpath(cwd)
        home = os.path.normpath(_home())
        genis = c == "/" or c == home or home.startswith(c.rstrip("/") + "/") or c.count("/") < 2
        if not genis and p.startswith(c.rstrip("/") + "/") and ".git" not in parts \
                and (_proje_dizini(c) or uretilen_alti(p, c)) \
                and not os.path.lexists(os.path.join(p, ".git")):
            return  # çalışma dizininin altı: sıradan temizlik (`rm -rf build`); depo geçmişi değil
    out.append(("yikici_silme", neden, label, p))


def _vault_ici(p: str, vault) -> bool:
    try:
        Path(os.path.realpath(p)).relative_to(Path(vault).resolve())
        return True
    except (OSError, ValueError):
        return False


def tempfile_dir() -> str:
    """Sistemin geçici dizini. `TMPDIR`i çağıran seçer: ev dizini, üstü ya da adında `tmp`/`temp` geçmeyen
    sıradan bir klasör geçici sayılmaz."""
    import tempfile
    t, ev = os.path.normpath(tempfile.gettempdir()), os.path.normpath(_home())
    bag = t[len(ev):] if t.startswith(ev + os.sep) else t
    if t == ev or ev.startswith(t.rstrip(os.sep) + os.sep) or not (
            t.startswith("/var/folders/") or {"tmp", "temp", ".tmp", ".cache"} & set(bag.lower().replace("\\", "/").split("/"))):
        return _FX_TMP[0]
    return t


def gate_label(word: str) -> str:
    return " ".join(str(word).split())[:60] or "?"


def _fx_destroy(name: str, args: list[str], cwd, vault, out: list) -> None:
    if name == "rm":
        recursive = any(a == "--recursive" or a == "--no-preserve-root"
                        or (a.startswith("-") and not a.startswith("--") and set(a[1:]) & set("rR")) for a in args)
        for t in _plain_args(args):
            _fx_cikis_hedefi(t, cwd, vault, out, "geri_donussuz_silme" if recursive else "dosya_silme")
    elif name == "unlink":
        for t in _plain_args(args):
            _fx_cikis_hedefi(t, cwd, vault, out, "dosya_silme")
    elif name == "shred":
        for t in _plain_args(args, ("-n", "--iterations", "-s", "--size", "--random-source")):
            _fx_cikis_hedefi(t, cwd, vault, out, "geri_donussuz_silme")
    elif name == "find":
        sil = "-delete" in args or any(a in ("-exec", "-execdir", "-ok", "-okdir") and k + 1 < len(args)
                                       and _siler(args[k + 1:]) for k, a in enumerate(args))
        if sil:
            for r in _find_hedefleri(args, cwd, vault):
                _fx_cikis_hedefi(r, cwd, vault, out, "geri_donussuz_silme", True)
    elif name == "rsync":
        kuru = any(a == "--dry-run" or (a.startswith("-") and not a.startswith("--") and "n" in a[1:]) for a in args)
        plain = _plain_args(args, ("-e", "--rsh", "-f", "--filter", "--exclude", "--include", "--exclude-from", "--include-from",
                                   "--files-from", "-T", "--temp-dir", "--backup-dir", "--log-file"))
        if len(plain) > 1 and not kuru and any(a.startswith("--del") for a in args):  # hedefte fazlalık olan her şey silinir
            if _sir_remote(plain[-1]):
                out.append(("yikici_silme", "cozulemeyen_hedef", gate_label(plain[-1])))
            else:
                _fx_cikis_hedefi(plain[-1], cwd, vault, out, "geri_donussuz_silme")
    elif name == "dd":
        for a in args:
            if a.startswith("of=/dev/") and not a.startswith(("of=/dev/null", "of=/dev/stdout", "of=/dev/stderr", "of=/dev/tty")):
                out.append(("yikici_silme", "cihaz_yazma", a[3:]))
    elif name.startswith("mkfs") or name in ("wipefs", "blkdiscard"):
        out.append(("yikici_silme", "cihaz_yazma", gate_label(next((a for a in args if a.startswith("/dev/")), name))))


_VT_ISTEMCI = frozenset({"psql", "mysql", "mariadb", "sqlite3", "sqlite", "duckdb", "clickhouse-client", "cockroach", "sqlcmd",
                         "mongosh", "mongo", "redis-cli", "valkey-cli"})
_VT_SILEN = re.compile(r"\bdrop\s+(?:table|database|schema|keyspace|collection)\b|\btruncate\s+(?:table\s+)?[\w\"`.]+|"
                       r"\bdelete\s+from\s+[\w\"`.]+\s*(?:;|$|[\"'])|\bdropDatabase\s*\(|\.drop\s*\(|\bflush(?:all|db)\b", re.I)


def _fx_veritabani(name: str, args: list[str], metinler: list[str], cwd, vault, out: list) -> None:
    """Veritabanı istemcisine verilen toplu silme (S-158): `DROP`, `TRUNCATE`, koşulsuz `DELETE`. Geçici ya da proje içindeki
    sqlite dosyası sayılmaz. SQL dosyasının içi okunmaz."""
    if name in ("docker", "podman", "kubectl"):
        i = next((k for k, a in enumerate(args) if _cmd(a) in _VT_ISTEMCI | {"dropdb", "mysqladmin"}), None)
        if i is None or "exec" not in args[:i]:
            return
        name, args, cwd = _cmd(args[i]), args[i + 1:], None
    if not (name == "dropdb" or (name == "mysqladmin" and "drop" in args)
            or (name in _VT_ISTEMCI and _VT_SILEN.search(" \n".join([*args, " ".join(metinler)])))):
        return
    if name in ("sqlite3", "sqlite", "duckdb") and cwd is not None:
        vt = next(iter(_plain_args(args, ("-cmd", "-init", "-separator", "-c"))), ":memory:")
        yoklama: list = []
        if vt != ":memory:":
            _fx_cikis_hedefi(vt, cwd, vault, yoklama, "dosya_silme")
        if not yoklama:
            return
    out.append(("yikici_silme", "veritabani_silme", name))


_YAYIN = {**dict.fromkeys(("npm", "pnpm", "yarn", "bun", "cargo", "poetry", "uv", "flit", "hatch", "pdm", "jsr", "vsce"),
                          frozenset({"publish", "unpublish", "yank"})),
          "twine": frozenset({"upload"}), "gem": frozenset({"push", "yank"})}


def _fx_yayin(name: str, args: list[str], out: list) -> None:
    """Paketi herkese açık kayda yayımlama (S-158): yayımlanan sürüm geri alınamaz. `--dry-run` sayılmaz."""
    duz = [a for a in args if not a.startswith("-")]
    if name == "yarn" and duz[:1] == ["npm"]:
        duz = duz[1:]
    if duz and duz[0] in _YAYIN.get(name, ()) and not {"--dry-run", "-n", "--help"} & set(args):
        out.append(("disari_gonderim", "paket_yayini", f"{name} {duz[0]}"))


def _fx_payment(name: str, args: list[str], out: list) -> None:
    low = [a.lower() for a in args]
    if name == "stripe" and set(low) & _FX_ODEME_STRIPE and set(low) & _FX_ODEME_FIIL:
        out.append(("odeme", "odeme_komutu", "stripe"))
    elif name == "cast" and low[:1] in (["send"], ["mktx"]):
        out.append(("odeme", "zincir_transferi", "cast"))
    elif name in ("solana", "spl-token") and "transfer" in low:
        out.append(("odeme", "zincir_transferi", name))
    elif name == "bitcoin-cli" and any(a in ("sendtoaddress", "sendmany", "send", "sendall") for a in low):
        out.append(("odeme", "zincir_transferi", name))
    elif name == "lncli" and any(a in ("payinvoice", "sendpayment", "sendcoins", "sendmany") for a in low):
        out.append(("odeme", "zincir_transferi", name))
    elif name == "aws" and any(a.startswith(("purchase-", "buy-")) for a in low):
        out.append(("odeme", "satin_alma", "aws"))
    elif name in ("gcloud", "az") and "billing" in low and any(a in ("link", "create", "update", "reservations") for a in low):
        out.append(("odeme", "fatura_hesabi", name))
    elif name in _FX_HTTP:
        host = next((a for a in args if _FX_ODEME_HOST.search(a)), None)
        if host is None:
            return
        yazma = any(a in _FX_VERI or a in _FX_DOSYA or (not a.startswith("--") and len(a) > 2 and a[:2] in ("-d", "-F", "-T"))
                    or any(a.startswith(k + "=") for k in _FX_VERI | _FX_DOSYA) for a in args)
        if not yazma:
            m = _opt_value(args, ("-X", "--request"))
            yazma = bool(m) and m.upper() in ("POST", "PUT", "PATCH", "DELETE")
        if yazma:
            h = re.sub(r"^[a-z][a-z0-9+.-]*://", "", host, flags=re.I).split("/")[0].split("@")[-1]
            out.append(("odeme", "api_cagrisi", h))
