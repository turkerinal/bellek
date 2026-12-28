"""Kabuk çözümleme, yazma hedefleri ve öneri kararları."""

from __future__ import annotations

import glob
import os
import re
import shlex
from pathlib import Path

from .. import pykod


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
            has_file = any(a in ("-f", "--file") or a.startswith("--file=") for a in args)
            for a in (plain if has_file else plain[1:]):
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
    from .. import duzey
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
    from ..yetki import _drop_data_heredocs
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
