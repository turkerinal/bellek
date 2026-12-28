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
from .security.secrets import (
    SIR_AG as SIR_AG, SIR_KOPYA as SIR_KOPYA, SIR_OKUYUCU as SIR_OKUYUCU, _home, _sir_label as _sir_label,
    _sir_mi, _sir_parts, _sir_pipelines, _sir_remote, _sir_values, secret_access as secret_access,
)
from .security.shell import (
    COMPRESSORS as COMPRESSORS, CONTENT_READERS as CONTENT_READERS, DESTRUCTIVE_ALL as DESTRUCTIVE_ALL,
    GIT_CONFIG_READ as GIT_CONFIG_READ, GIT_READ_UNLESS_ARGS as GIT_READ_UNLESS_ARGS, GIT_WRITE as GIT_WRITE,
    INTERPRETERS, OPT_TARGET as OPT_TARGET, RECURSIVE_DESTRUCTIVE as RECURSIVE_DESTRUCTIVE,
    RESERVED as RESERVED, SHELLS, SHELL_TOOLS as SHELL_TOOLS, WRAPPERS as WRAPPERS, WRITE_ALL as WRITE_ALL,
    WRITE_DEST as WRITE_DEST, _Ctx, _HEREDOC as _HEREDOC, _MAX_DEPTH, _OPS as _OPS, _REDIR, _SUBST, _cmd,
    _drop_opts, _flag_value, _opt_value, _plain_args, _segments as _segments, _sh_c, _strip_heredocs,
    _substitutions as _substitutions, _tokens, _unwrap, command_text as command_text, commands,
    proposal_decision as proposal_decision, push_calls as push_calls, user_shell_api as user_shell_api,
    write_targets as write_targets,
)


# ---------------------------------------------------------------- etkiler: yıkıcı silme / dışa gönderim / ödeme
#
# G-02 (`GUVENLIK-DENETIM-2026-12-09` (v0.104.1 git geçmişinde)): politikanın `destructive`, `external_comm`, `payment` eksenleri kabuk
# kapısının canlı yolunda hiç sorulmuyordu. Bu bölüm KARAR VERMEYEN üç sezgi sağlar; kabuk sınıfları (`kabuksinif`:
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
    tekrar yok. Ayrıştırılamayan parça sessizce atlanır (sezgi; asla istisna yükseltmez)."""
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
    """Betikte atanan değişkenlerle kurulan yolları açar (`P=/tmp/x; rm -rf "$P/a"`): 14 ölçülen eşleşmenin çoğu buydu.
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


def _bagli_ust(word: str, cwd: str | None) -> str:
    """`bağ/../x`: çekirdek önce sembolik bağı izler. Yazılı sadeleştirme başka yere çıkıyorsa gerçek yolu döndürür."""
    ham = os.path.join(cwd or "", re.sub(r"^~(?=/|$)", lambda _m: _home(), word))
    if ".." not in ham.split("/") or not os.path.isabs(ham) or os.path.realpath(ham) == os.path.realpath(os.path.normpath(ham)):
        return word
    ust, ad = os.path.split(ham.rstrip("/"))
    return os.path.realpath(ham) if ad == ".." else os.path.join(os.path.realpath(ust), ad)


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
    gercek = _bagli_ust(word, cwd)
    word, turemis = gercek, turemis or gercek != word  # bağ üstünden vault'a çıkan yolu yazma kapısı görmez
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
