"""Python kodunda hangi dizge bir YAZMA hedefidir? (S-144)

Kabuk kapısı yorumlayıcı koduna (`python3 -c`, heredoc gövdesi) eskiden metin gözüyle bakardı: kodda herhangi bir yazma
belirtisi varsa koddaki HER dizge hedef sayılırdı. Bir haftalık ölçümde bu kuralın reddettiği çağrıların hepsi
okumaydı (`open('log/x')`, `x['dizin']=='/kasa'`, `['./bellek','show',…]`). Burada kod çözümlenir (`ast`) ve her
dizgenin nereye aktığı izlenir:

- yalnız okuyan bir yere giden dizge (okuma kipli `open`, karşılaştırma, `read_text`, dosyaya yazılan METİN, sözlük
  anahtarı…) aday DEĞİLDİR;
- yazan bir yere ya da TANINMAYAN bir yere giden dizge adaydır (şüphede aday);
- alt süreç argümanları (`subprocess.run([...])`, `os.system("…")`) kabuk komutu gibi ayrıca çözümlenir.

Kod çalıştırılmaz. Çözümlenemeyen kod için `incele` None döner; çağıran eski metin sezgisine düşer. En iyi çabadır:
çalışma anında kurulan yol (`chr(110)+…`) yine görülmez (RR-3).
"""

from __future__ import annotations

import ast
import fnmatch
import re
import warnings

OKU, YAZ, ARGV, BETIK, BILINMEZ = "oku", "yaz", "argv", "betik", "?"
KOD_AZAMI = 400_000

_YOL_KUR = frozenset({"Path", "PurePath", "PosixPath", "str", "fspath", "join", "expanduser", "expandvars", "abspath",
                      "realpath", "normpath", "dirname", "basename", "list", "tuple", "set", "sorted", "reversed", "iter",
                      "enumerate", "zip", "dict", "chain", "next", "deepcopy"})
_OKU_FN = frozenset({"print", "len", "isfile", "isdir", "exists", "lexists", "islink", "listdir", "scandir", "walk",
                     "glob", "iglob", "rglob", "getsize", "getmtime", "stat", "lstat", "isinstance", "hasattr", "int",
                     "float", "bool", "ord", "hash", "repr", "any", "all", "sum", "min", "max", "startswith", "endswith",
                     "count", "find", "rfind", "index", "split", "rsplit", "splitlines", "partition", "rpartition",
                     "strip", "lstrip", "rstrip", "encode", "decode", "match", "fullmatch", "search", "findall",
                     "finditer", "sub", "subn", "strptime", "strftime", "fromisoformat", "fromtimestamp", "loads",
                     "dumps", "write", "writelines", "write_text", "write_bytes", "is_relative_to", "relative_to",
                     "get", "getenv", "execute", "executemany", "sha256", "md5", "read", "seek", "update", "b64decode",
                     "b64encode", "fromhex", "import_module", "add_argument", "now", "astimezone", "ZoneInfo", "Counter",
                     "SystemExit", "ValueError", "RuntimeError", "AssertionError", "exit", "DictReader", "urlopen",
                     "Request", "quote", "unquote", "urlparse", "ljust", "rjust", "center", "round", "sleep"})
# Alıcı (yöntemin sahibi) için: okuyan yöntemler ve dizge/yol üretip akışı sürdürenler.
_OKU_METOT = frozenset({"read_text", "read_bytes", "exists", "is_file", "is_dir", "iterdir", "glob", "rglob", "stat",
                        "lstat", "startswith", "endswith", "count", "find", "rfind", "index", "encode", "match", "isdigit",
                        "is_relative_to", "samefile", "readlink", "items", "keys", "values", "get", "is_symlink"})
_SURDUR_METOT = frozenset({"join", "format", "strip", "lstrip", "rstrip", "lower", "upper", "split", "rsplit", "splitlines",
                           "resolve", "expanduser", "absolute", "with_name", "with_suffix", "joinpath", "relative_to",
                           "as_posix", "copy", "decode", "removeprefix", "removesuffix", "title", "partition"})
_YAZ_METOT = frozenset({"write_text", "write_bytes", "unlink", "rmdir", "mkdir", "touch", "rename", "chmod", "symlink_to",
                        "hardlink_to", "link_to", "lchmod"})
_YAZ_FN = frozenset({"remove", "unlink", "rmdir", "removedirs", "rmtree", "rename", "renames", "mkdir", "makedirs", "chmod",
                     "chown", "truncate", "symlink", "link", "mkfifo", "utime", "extractall", "lchown", "open_w"})
_KOPYA_FN = frozenset({"copy", "copy2", "copyfile", "copytree", "copymode", "copystat"})
_SUREC_FN = frozenset({"run", "call", "check_call", "check_output", "Popen", "getoutput", "getstatusoutput", "system",
                       "popen", "create_subprocess_exec", "create_subprocess_shell", "pty_spawn", "execv", "execvp",
                       "execve", "execl", "execlp", "spawnv", "spawnl", "spawnvp", "posix_spawn"})
_OPAK_FN = frozenset({"getattr", "exec", "eval", "compile", "__import__", "CDLL"})
_YIKICI = frozenset({"rmtree", "move", "rename", "renames", "remove", "unlink", "rmdir", "removedirs", "copytree",
                     "extractall", "getattr", "exec", "eval", "__import__", "CDLL"})


class Sonuc:
    """`yollar`: aday yazma hedefleri [(dizge, kesin yazılan mı)]; `argvler`: alt süreç çağrıları [(sözcükler, dizin)];
    `betikler`: kabuk dizgeleri [(metin, dizin)]; `kodlar`: `exec` edilen kod; `dizinler`: `os.chdir` hedefleri;
    `silinen`: `rmtree` hedefleri (çözülemeyen None)."""

    def __init__(self):
        self.yollar: list[tuple[str, bool]] = []
        self.argvler: list[tuple[list[str], str | None]] = []
        self.betikler: list[tuple[str, str | None]] = []
        self.kodlar: list[str] = []
        self.dizinler: list[str] = []
        self.silinen: list[str | None] = []
        self.yazar = self.yikici = self.opak = False


def _ayristir(kod: str):
    """`ast.parse`, kodun kendi uyarıları (`SyntaxWarning`) kancanın hata çıktısına düşmeden."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return ast.parse(kod)


def _ad(fn) -> str:
    return fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""


def _sahip(fn) -> str:
    """`os.remove` → `os`; `sys.path.insert` → `sys.path`; adlandırılamayan → boş."""
    if not isinstance(fn, ast.Attribute):
        return ""
    try:
        s = ast.unparse(fn.value)
    except Exception:  # noqa: BLE001
        return ""
    return s if len(s) < 60 else ""


def _sabit(n) -> str | None:
    return n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else None


def _kip_yazar(call: ast.Call, sira: int) -> bool:
    """`open(yol, kip)` yazıyor mu? Kip sabit değilse evet (şüphede yazar)."""
    kip = call.args[sira] if len(call.args) > sira else next((k.value for k in call.keywords if k.arg == "mode"), None)
    if any(k.arg is None for k in call.keywords) or any(isinstance(a, ast.Starred) for a in call.args):
        return True
    if kip is None:
        return False
    s = _sabit(kip)
    return s is None or bool(set(s) & set("wax+"))


class _Cozum:
    def __init__(self, agac):
        self.agac = agac
        self.ust: dict = {}
        self.yuk: dict[str, list] = {}
        self.islev: dict[str, ast.AST] = {}
        self.cagrilar: list[ast.Call] = []
        for n in ast.walk(agac):
            for c in ast.iter_child_nodes(n):
                self.ust[c] = n
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load):
                self.yuk.setdefault(n.id, []).append(n)
            elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                self.islev[n.name] = n
            elif isinstance(n, ast.Call):
                self.cagrilar.append(n)
        self._bellek: dict = {}
        self.sqlite_okur = self._sqlite_okur()

    def _sqlite_okur(self) -> bool:
        for c in self.cagrilar:
            if _ad(c.func) in ("execute", "executemany", "executescript"):
                s = _sabit(c.args[0]) if c.args else None
                if s is None or _ad(c.func) == "executescript" or not s.lstrip().lower().startswith(
                        ("select", "pragma", "with", "explain")) or any(
                        w in s.lower() for w in ("insert ", "delete ", "update ", "drop ", "attach ")):
                    return False
        return True

    # -- akış
    def akis(self, n, gor: frozenset = frozenset()) -> frozenset:
        if n in self._bellek:
            return self._bellek[n]
        r = frozenset(self._akis(n, gor))
        if not gor:
            self._bellek[n] = r
        return r

    def _isim(self, hedef, gor) -> set:
        adlar = [x.id for x in ast.walk(hedef) if isinstance(x, ast.Name)]
        if not adlar or any(isinstance(x, (ast.Attribute, ast.Subscript)) for x in ast.walk(hedef)):
            return {BILINMEZ}
        return self._adlar(adlar, gor)

    def _adlar(self, adlar, gor) -> set:
        out: set = set()
        for ad in adlar:
            if ad in gor:
                continue
            for y in self.yuk.get(ad, []):
                out |= self.akis(y, gor | {ad})
        return out or {OKU}

    def _akis(self, n, gor) -> set:
        p = self.ust.get(n)
        if p is None or isinstance(p, (ast.Compare, ast.Expr, ast.Assert, ast.UnaryOp, ast.If, ast.While, ast.Raise)):
            return {OKU}
        if isinstance(p, ast.keyword):
            c = self.ust.get(p)
            return self._arg(c, n, None, p.arg, gor) if isinstance(c, ast.Call) else {BILINMEZ}
        if isinstance(p, ast.Call):
            if n is p.func:
                return {OKU}
            i = next((k for k, a in enumerate(p.args) if a is n), None)
            return self._arg(p, n, i, None, gor)
        if isinstance(p, ast.Attribute):
            c = self.ust.get(p)
            if isinstance(c, ast.Call) and c.func is p:
                return self._metot(c, p.attr, gor)
            return set(self.akis(p, gor))
        if isinstance(p, ast.Subscript):
            return {OKU} if n is p.slice else set(self.akis(p, gor))
        if isinstance(p, (ast.BinOp, ast.JoinedStr, ast.FormattedValue, ast.List, ast.Tuple, ast.Set, ast.Starred, ast.IfExp,
                          ast.BoolOp, ast.Dict, ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            if isinstance(p, ast.IfExp) and n is p.test:
                return {OKU}
            return set(self.akis(p, gor))
        if isinstance(p, ast.Assign):
            out: set = set()
            for t in p.targets:
                out |= self._isim(t, gor)
            return out
        if isinstance(p, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)):
            out = self._isim(p.target, gor)
            return out | (set(self.akis(p, gor)) if isinstance(p, ast.NamedExpr) else set())
        if isinstance(p, (ast.For, ast.AsyncFor, ast.comprehension)) and n is p.iter:
            return self._isim(p.target, gor)
        if isinstance(p, ast.comprehension):
            return {OKU}  # süzgeç koşulu
        return {BILINMEZ}

    def _metot(self, c: ast.Call, ad: str, gor) -> set:
        if ad == "open":
            return {YAZ} if _kip_yazar(c, 0) else {OKU}
        if ad == "replace":
            return {YAZ} if len(c.args) + len(c.keywords) == 1 else set(self.akis(c, gor))
        if ad in _YAZ_METOT:
            return {YAZ}
        if ad in _OKU_METOT or (ad == "join" and _sabit(c.func.value) is not None):  # `'/'.join(…)`: ayraç yol değildir
            return {OKU}
        return set(self.akis(c, gor)) if ad in _SURDUR_METOT else {BILINMEZ}

    def _arg(self, c: ast.Call, n, i: int | None, kw: str | None, gor) -> set:
        ad, sahip = _ad(c.func), _sahip(c.func)
        if ad == "open" and sahip in ("", "io", "codecs", "os"):
            if i == 0 or kw == "file":
                return {YAZ} if sahip == "os" or _kip_yazar(c, 1) else {OKU}
            return {OKU}
        if ad in ("exec", "eval", "compile"):
            return {OKU}  # sabit kod ayrıca çözümlenir (`kodlar`)
        if ad in _SUREC_FN and (sahip in ("subprocess", "os", "asyncio", "sp", "pty") or not sahip):
            if i == 0 or kw == "args":
                return {BETIK} if ad in ("system", "popen", "getoutput", "getstatusoutput", "create_subprocess_shell") \
                    else {ARGV}
            return {OKU} if kw or ad in ("run", "call", "check_call", "check_output", "Popen") else {BILINMEZ}
        if sahip == "sys.path":
            return {OKU}
        if ad == "connect" and sahip.startswith("sqlite"):
            return {OKU} if self.sqlite_okur else {YAZ}
        if ad == "chdir":
            return {OKU}
        if ad in _KOPYA_FN and sahip == "shutil":
            return {OKU} if i == 0 else {YAZ}
        if ad in _YAZ_FN or (ad in ("move", "replace") and sahip in ("os", "shutil")):
            return {YAZ} if sahip in ("os", "shutil", "") else {BILINMEZ}
        if ad == "replace":
            return {YAZ} if len(c.args) + len(c.keywords) == 1 else {OKU}
        if ad == "dump" and i == 0:
            return {OKU}
        if ad in ("rename", "symlink_to", "hardlink_to"):
            return {YAZ}
        if ad in self.islev and not sahip and i is not None:
            par = self.islev[ad].args
            adlar = [a.arg for a in [*par.posonlyargs, *par.args]]
            return self._adlar([adlar[i]], gor) if i < len(adlar) else {BILINMEZ}
        if ad in ("join", "joinpath") or (ad in _YOL_KUR):
            return set(self.akis(c, gor))
        return {OKU} if ad in _OKU_FN else {BILINMEZ}

    # -- silinen yol
    def _baglar(self) -> dict[str, list]:
        """Ad → ona bağlanan ifadeler; değeri izlenemeyen bağlama (işlev argümanı, `with`, döngü) None."""
        if hasattr(self, "_bag"):
            return self._bag
        bag: dict[str, list] = {}
        izlenen = set()
        for n in ast.walk(self.agac):
            hedefler = n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, (ast.AnnAssign, ast.NamedExpr)) else []
            for t in hedefler:
                if isinstance(t, ast.Name):
                    izlenen.add(t)
                    bag.setdefault(t.id, []).append(n.value)
            if isinstance(n, (ast.For, ast.comprehension)) and isinstance(n.target, ast.Name) \
                    and isinstance(n.iter, (ast.List, ast.Tuple, ast.Set)):
                izlenen.add(n.target)
                bag.setdefault(n.target.id, []).extend(n.iter.elts)
            elif isinstance(n, (ast.For, ast.comprehension)) and isinstance(n.target, ast.Name):
                it = n.iter
                while isinstance(it, ast.Call) and _ad(it.func) in ("sorted", "list", "set", "tuple") and it.args:
                    it = it.args[0]
                if isinstance(it, ast.Call) and _ad(it.func) in ("glob", "rglob", "iglob"):
                    izlenen.add(n.target)
                    bag.setdefault(n.target.id, []).append(it)
            if isinstance(n, ast.withitem) and isinstance(n.optional_vars, ast.Name) \
                    and isinstance(n.context_expr, ast.Call) and _ad(n.context_expr.func) == "TemporaryDirectory":
                izlenen.add(n.optional_vars)
                bag.setdefault(n.optional_vars.id, []).append(n.context_expr)
            if isinstance(n, ast.arg):
                bag.setdefault(n.arg, []).append(None)
        for n in ast.walk(self.agac):
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n not in izlenen:
                bag.setdefault(n.id, []).append(None)
        self._bag = bag
        return bag

    def _desen(self, n, gor: frozenset) -> list[str] | None:
        """`kok.rglob(desen)` / `glob.glob(yol)`: eşleşenlerin yeri. Dar desen `find -name` gibi işaretlenir (kök proje klasörünün
        kendisiyse sıradan temizlik), değilse kökün kendisi (altındaki her şey gidebilir)."""
        from .shellgate import _FX_SUZULEN, _find_dar
        desen = _sabit(n.args[0])
        if isinstance(n.func, ast.Attribute) and _sahip(n.func) != "glob":
            kok = self.yol(n.func.value, gor)
        elif desen is None:
            return None
        else:
            bas = re.split(r"[*?\[]", desen)[0]
            kok = [bas.rpartition("/")[0] or ("/" if bas.startswith("/") else ".")]
            desen = desen.rsplit("/", 1)[-1]
        if kok is None:
            return None
        if any(fnmatch.fnmatchcase(".git", x) and x.startswith(".") for x in (_sabit(n.args[0]) or "").split("/")):
            return [k if ".git" in k.split("/") else k.rstrip("/") + "/.git" for k in kok]
        dar = desen is not None and "/" not in desen and _find_dar([".", "-name", desen])
        return [k.rstrip("/") + "/" + _FX_SUZULEN if dar else k or "/" for k in kok]

    def yol(self, n, gor: frozenset = frozenset()) -> list[str] | None:
        """İfadenin alabileceği sabit yollar (`Path("a") / "b"`, `expanduser("~/x")`, `mkdtemp()`); bilinmiyorsa None."""
        import itertools
        s = _sabit(n)
        if s is not None:
            return [s]

        def ekle(parcalar, ayrac) -> list[str] | None:
            ds = [self.yol(p, gor) for p in parcalar]
            if not ds or any(d is None for d in ds):
                return None
            out = []
            for t in itertools.islice(itertools.product(*ds), 17):
                y = t[0]
                for p in t[1:]:
                    y = p if ayrac and p.startswith(("/", "~")) else y.rstrip("/") + ayrac + p if ayrac else y + p
                out.append(y)
            return out if len(out) <= 16 else None
        if isinstance(n, ast.Name):
            b = self._baglar().get(n.id)
            if not b or n.id in gor:
                return None
            ds = [None if x is None else self.yol(x, gor | {n.id}) for x in b]
            return None if any(d is None for d in ds) else [y for d in ds for y in d][:17]
        if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Div, ast.Add)):
            return ekle([n.left, n.right], "/" if isinstance(n.op, ast.Div) else "")
        if isinstance(n, ast.JoinedStr):
            return ekle([v.value if isinstance(v, ast.FormattedValue) else v for v in n.values], "")
        if isinstance(n, ast.Subscript) and _sahip(ast.Attribute(value=n.value, attr="x")) == "os.environ":
            return ["~"] if _sabit(n.slice) == "HOME" else None
        if isinstance(n, ast.Call):
            ad, sahip = _ad(n.func), _sahip(n.func)
            if ad in ("mkdtemp", "TemporaryDirectory"):
                d = next((k.value for k in n.keywords if k.arg == "dir"), n.args[2] if len(n.args) > 2 else None)
                return ["/tmp/mktemp"] if d is None else ekle([d, ast.Constant(value="mktemp")], "/")
            if ad == "home" and not n.args:
                return ["~"]
            if ad in ("glob", "rglob", "iglob") and n.args:
                return self._desen(n, gor)
            if ad in ("cwd", "getcwd") and not n.args:
                return ["."]
            ayrac = _sabit(n.func.value) if ad == "join" and isinstance(n.func, ast.Attribute) else None
            if ayrac is not None:  # `'/'.join([...])`
                return ekle(n.args[0].elts, ayrac) if n.args and isinstance(n.args[0], (ast.List, ast.Tuple)) else None
            if ad in ("Path", "PurePath", "PosixPath", "join", "joinpath") and n.args:
                return ekle([*([n.func.value] if ad == "joinpath" else []), *n.args], "/")
            if ad in ("str", "fspath", "expanduser", "abspath", "realpath", "normpath") and len(n.args) == 1:
                return self.yol(n.args[0], gor)
            if ad in ("resolve", "absolute", "expanduser") and not n.args and isinstance(n.func, ast.Attribute) \
                    and sahip not in ("os.path",):
                return self.yol(n.func.value, gor)
        return None

    # -- sözcükler
    def sozcuk(self, n) -> str:
        """argv öğesi: sabit dizge kendisi, `sys.executable` python3, f-dizgesi/değişken çözülemeyen `$X`."""
        s = _sabit(n)
        if s is not None:
            return s
        if isinstance(n, ast.JoinedStr):
            return "".join(_sabit(v) if _sabit(v) is not None else "$X" for v in n.values)
        try:
            return "python3" if ast.unparse(n) == "sys.executable" else "$X"
        except Exception:  # noqa: BLE001
            return "$X"

    def cwd(self, n, gor: int = 0) -> str | None:
        """Listeyi/dizgeyi alan alt süreç çağrısının sabit `cwd=`i (yalnız doğrudan argümansa)."""
        p = self.ust.get(n)
        if isinstance(p, ast.Call):
            return next((_sabit(k.value) for k in p.keywords if k.arg == "cwd"), None)
        return None


def incele(kod: str, derinlik: int = 0) -> Sonuc | None:
    """Kodun yazma hedefi adayları ve alt süreç çağrıları; çözümlenemezse None."""
    if not kod or len(kod) > KOD_AZAMI or derinlik > 4:
        return None
    try:
        agac = _ayristir(kod)
        c = _Cozum(agac)
        s = Sonuc()
        for k in c.cagrilar:
            ad, sahip = _ad(k.func), _sahip(k.func)
            if ad == "open":
                s.yazar |= _kip_yazar(k, 0 if isinstance(k.func, ast.Attribute) and sahip not in ("io", "codecs", "os") else 1) \
                    or sahip == "os"
            elif ad == "replace":
                tek = len(k.args) + len(k.keywords) == 1 or sahip == "os"
                s.yazar |= tek
                s.yikici |= tek
            elif ad in _YAZ_FN | _YAZ_METOT | _KOPYA_FN | _OPAK_FN | {"move", "connect", "save", "savefig", "to_csv"}:
                s.yazar = True
            s.yikici |= ad in _YIKICI
            s.opak |= ad in _OPAK_FN
            if ad in ("exec", "eval", "compile") and k.args and _sabit(k.args[0]) is not None:
                s.kodlar.append(_sabit(k.args[0]))
            if ad in ("rmtree", "remove_tree"):
                a = k.args[0] if k.args else next((x.value for x in k.keywords if x.arg == "path"), None)
                s.silinen += (c.yol(a) if a is not None else None) or [None]
            if ad == "chdir" and k.args and _sabit(k.args[0]) is not None:
                s.dizinler.append(_sabit(k.args[0]))
        for n in ast.walk(agac):
            if isinstance(n, (ast.List, ast.Tuple)) and n.elts and ARGV in c.akis(n):
                s.argvler.append(([c.sozcuk(e) for e in n.elts], c.cwd(n)))
            elif isinstance(n, ast.JoinedStr):
                if c.akis(n) & {BETIK, ARGV} and not isinstance(c.ust.get(n), (ast.List, ast.Tuple)):
                    s.betikler.append((c.sozcuk(n), c.cwd(n)))
            v = _sabit(n)
            if v is None or isinstance(c.ust.get(n), (ast.JoinedStr,)):
                continue
            ak = c.akis(n)
            if ak & {BETIK, ARGV} and not isinstance(c.ust.get(n), (ast.List, ast.Tuple)):
                s.betikler.append((v, c.cwd(n)))
            if ak & {YAZ, BILINMEZ}:
                s.yollar.append((v, YAZ in ak))
        return s
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def metinsiz(kod: str) -> str | None:
    """Kod, birden çok satırlı dizgeleri (dosyaya yazılan metin) boşaltılmış olarak; çözümlenemezse None."""
    try:
        agac = _ayristir(kod)

        class _Sil(ast.NodeTransformer):
            def visit_Constant(self, n):  # noqa: N802 — ast API'si
                return ast.copy_location(ast.Constant(value=""), n) if isinstance(n.value, str) and "\n" in n.value else n
        return ast.unparse(_Sil().visit(agac))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None
