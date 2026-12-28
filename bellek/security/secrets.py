"""Kabuk komutlarındaki sır erişimlerini sınıflandırma."""

from __future__ import annotations

import os
import re

from .shell import (
    INTERPRETERS, SHELLS, _MAX_DEPTH, _OPS, _REDIR, _STR, _SUBST, _TAR_ARGOPT, _cmd, _flag_value,
    _opt_value, _strip_heredocs, _substitutions, _tar_scan, _tokens, _unwrap,
)


# ---------------------------------------------------------------- sır okuma / sızdırma (sınıf `sir_sizdirma`)
#
# Yazma kapısından ayrı, KARAR VERMEYEN bir sezgi: komut bir sır dosyasını (özel anahtar, `.env`, kimlik dosyası)
# içeriğini dökerek okuyor (`okuma`), kopyalıyor/arşivliyor (`kopyalama`) ya da ağa gönderiyor mu (`sizdirma`;
# okuma + ağ komutu aynı boru hattında ya da `$(…)` içinde de sızdırmadır). `kabuksinif` yalnız sızdırmayı reddeder;
# okuma serbesttir (S-161). Bilinçli sınırlar: listeleme/varlık denetimi (`ls`, `stat`, `test -f`), açık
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
    Sıra korunur, tekrar yok. Ayrıştırılamayan parça sessizce atlanır (sezgi; asla istisna yükseltmez)."""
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
        elif name == "curl" and a.startswith("-") and not a.startswith("--") and len(a) > 2 and a[:2] not in atla and (
                a[2:].startswith(("@", "<")) or "=@" in a[2:] or "=<" in a[2:]):
            plain.append(a[2:])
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
