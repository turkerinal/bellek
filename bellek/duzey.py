"""Üç onay düzeyi (S-144): bir işin onaysız mı, tek dokunuşla mı, PIN'le mi yapılacağının TEK tanımı.

Aynı tablo her yerde geçerlidir: OpenCode, Claude Code ve agy kancası, `bellek iste`, Telegram, sohbete yazılan onay kodu (S-167).

  onaysiz : okuma, proje içi düzenleme, test, yerel commit, dal işleri, hafıza yazma, senkron, kendi hesabının deposuna
            olağan `git push`, geçici/yeniden üretilebilir dosyaların silinmesi.
  dugme   : geri alınabilir ama geniş etkili: başka hesabın deposuna gönderim, sürüm/iş akışı, resmi depodan paket,
            cihaz ve zamanlayıcı ayarı, commit onayı, vault'ta git işlemi.
  pin     : root komutu, geri alınamaz silme (tek dosya, veritabanı, hedefi belirsiz ya da uzak makinedeki dahil), paket yayını, uzaktaki geçmişi yeniden yazan/silen gönderim, depo silme/devir/görünürlük,
            sır ya da vault içeriğinin dışarı çıkması, ödeme, onay/izin sisteminin kendisini gevşetme.

Kararsız iş tek dokunuşa, geri alınamıyorsa PIN'e düşer. `yasak`: hiçbir onayla bu yoldan yapılmaz (nedeni ve doğru yolu
yazılır). Kabuk çözümlemesi en iyi çabadır (`shellgate`, RESIDUAL-RISK); asıl root sınırı sudoers'tır (S-161: PIN yardımcısı kaldırıldı).
"""

from __future__ import annotations

import glob
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import gate, shellgate

ONAYSIZ, DUGME, PIN = "onaysiz", "dugme", "pin"
_SIRA = {ONAYSIZ: 0, DUGME: 1, PIN: 2}
ADLAR = {ONAYSIZ: "onaysız", DUGME: "tek dokunuş", PIN: "PIN"}

# Onay boğazından (`yetki.ask_consent`) geçen iş türleri. Bağlam kendi `duzey`ini taşıyorsa o geçerlidir; bilinmeyen tür
# tek dokunuştur.
_TUR = {"yetki": PIN, "cihaz": DUGME, "onay": DUGME, "commit_onayla": DUGME, "oneri": DUGME, "github": DUGME, "iste": DUGME}
YETKI_DUGME = frozenset({"resmi-paket-kur"})  # root kataloğunda yalnız resmi depodan paket tek dokunuştur


def en_yuksek(*d: str) -> str:
    return max(d, key=_SIRA.__getitem__, default=ONAYSIZ)


def baglam_duzeyi(baglam: dict | None) -> str:
    b = baglam if isinstance(baglam, dict) else {}
    if b.get("duzey") in (DUGME, PIN):
        return b["duzey"]
    if b.get("tur") == "yetki" and str(b.get("eylem")) in YETKI_DUGME:
        return DUGME
    return _TUR.get(str(b.get("tur")), DUGME)


@dataclass
class Karar:
    duzey: str = ONAYSIZ
    nedenler: list[str] = field(default_factory=list)
    yasak: str | None = None

    def ekle(self, duzey: str, neden: str) -> None:
        self.duzey = en_yuksek(self.duzey, duzey)
        if neden not in self.nedenler:
            self.nedenler.append(neden)


# ---------------------------------------------------------------- gh

# Yalnız OKUYAN işler (izin listesi). Burada ve aşağıdaki tablolarda olmayan her iş tek dokunuş, silen/devreden iş PIN'dir.
_GH_OKU = frozenset({"list", "view", "status", "checks", "diff", "download", "watch", "checkout", "clone", "browse", "verify",
                     "verify-asset", "trusted-root", "get", "logs", "field-list", "item-list", "show", "check", "search",
                     "set-default", "gitignore", "license"})
_GH_OKU_ALT = frozenset({"", "search", "browse", "status", "help", "version", "completion", "licenses", "co"})
_GH_ESAD_ALT = {"ext": "extension", "extensions": "extension", "cs": "codespace"}
_GH_ESAD = {"new": "create", "remove": "delete", "ls": "list", "co": "checkout"}
# Geri alınabilir günlük işler: kendi hesabının deposunda onaysız, başkasınınkinde tek dokunuş (`gh_izinli`).
GH_GERI = {
    "pr": frozenset({"create", "comment", "review", "edit", "close", "reopen", "ready", "update-branch", "merge", "revert",
                     "lock", "unlock"}),
    "issue": frozenset({"create", "comment", "edit", "close", "reopen", "pin", "unpin", "lock", "unlock", "develop"}),
    "label": frozenset({"create", "edit", "clone"}),
    "run": frozenset({"rerun", "cancel"}),
}
GH = {
    ("release", "create"): DUGME, ("release", "upload"): DUGME, ("release", "edit"): DUGME,
    ("repo", "fork"): DUGME, ("repo", "rename"): DUGME, ("repo", "archive"): DUGME, ("repo", "unarchive"): DUGME,
    ("workflow", "run"): DUGME, ("workflow", "enable"): DUGME, ("workflow", "disable"): DUGME,
    ("label", "delete"): DUGME, ("cache", "delete"): DUGME,
}
_GH_PIN_ALT = frozenset({"secret", "variable", "ssh-key", "gpg-key", "gist"})  # okuma dışı her iş: sır, erişim, dışa içerik
_GH_PIN_ISLEM = re.compile(r"delete|remove|purge|transfer")
GH_YASAK = {"auth": "hesap oturumu ve belirteç işleri", "codespace": "uzak makine", "alias": "gh'nin kendi ayarı",
            "config": "gh'nin kendi ayarı", "extension": "kod kuran gh eklentisi"}
# Yazan `gh api` yollarında geri alınamayan ya da erişimi değiştiren parçalar.
_API_PIN = re.compile(r"visibility|\bprivate\b|collaborators|/keys|deploy|hooks|secrets|variables|transfer|protection|"
                      r"rulesets|permissions|git/refs|\bforce\b|/installations|/teams|/memberships|/access", re.I)


def _gh_ayikla(words: list[str]) -> tuple[str, str, list[str]]:
    """(`alt`, `işlem`, kalan) — genel `-R/--repo` seçenekleri atlanır; işlemin eş adı (`remove`, `new`) asıl adıyla döner."""
    i, konum = 1, []
    while i < len(words) and len(konum) < 2:
        a = words[i]
        if a in ("-R", "--repo", "--hostname"):
            i += 2
            continue
        if not a.startswith("-"):
            konum.append(i)
        i += 1
        if len(konum) == 1 and words[konum[0]] == "api":
            break
    alt = words[konum[0]] if konum else ""
    alt = _GH_ESAD_ALT.get(alt, alt)
    if alt == "api":
        return alt, "", words[konum[0] + 1:]
    islem = words[konum[1]] if len(konum) > 1 else ""
    return alt, _GH_ESAD.get(islem, islem), words[(konum[1] if len(konum) > 1 else konum[0] if konum else 0) + 1:]


# `"$(cat <<'E' … E)"`: tırnaklı heredoc olduğu gibi metindir.
_HEREDOC_METNI = re.compile(r"\$\(\s*cat\s*<<-?\s*'(\w+)'[ \t]*\n(.*)\n[ \t]*\1\s*\)", re.S)


def _gh_api_duzeyi(kalan: list[str]) -> tuple[str, str]:
    from .githubyaz import _GH_API_YAZ, api_coz, api_yontemi
    y, (ops, konum) = api_yontemi(kalan), api_coz(kalan)
    alanlar = [v for ad, v in ops if ad in ("--field", "--raw-field")]
    girdi = any(ad == "--input" for ad, _ in ops)
    dosya_alani = any(ad == "--field" and v.partition("=")[2].startswith("@") for ad, v in ops)  # `-f` düz metindir
    ad = f"gh api {y}: GitHub'a doğrudan yazan çağrı"
    if any(re.fullmatch(r"(?:https?://[^/]+)?/?graphql/?(?:\?.*)?", k, re.I) for k in konum):
        # GraphQL hep POST'tur: yalnız metni TAMAMEN görünen ve değişiklik içermeyen sorgu okumadır (`$ad` sorgunun kendi
        # değişkeni de olabilir: metin `query`/`{` ile başlıyorsa öyle sayılır).
        sorgu = [v.split("=", 1)[1].strip() for v in alanlar if v.startswith("query=")]
        sorgu = [m[2].strip() if (m := _HEREDOC_METNI.fullmatch(v)) else v for v in sorgu]
        gizli = (any(v.startswith("@") or "$(" in v or "`" in v or not re.match(r"query\b|\{|fragment\b", v) for v in sorgu)
                 or dosya_alani)
        if girdi or gizli or any(re.search(r"\bmutation\b", v) for v in alanlar):
            return PIN, ad
        return (ONAYSIZ if sorgu else DUGME), ad
    if y not in _GH_API_YAZ and y in ("GET", "HEAD") and not girdi and not dosya_alani:
        return ONAYSIZ, ad
    return (PIN if y == "DELETE" or girdi or dosya_alani or _API_PIN.search(" ".join([*konum, *alanlar])) else DUGME), ad


def gh_duzeyi(words: list[str]) -> tuple[str, str]:
    """`gh` çağrısının düzeyi ve açıklaması; yalnız okuyorsa ONAYSIZ. Deponun kime ait olduğuna `gh_izinli` bakar."""
    alt, islem, kalan = _gh_ayikla(words)
    ad = f"gh {alt} {islem}".strip()
    if alt == "api":
        return _gh_api_duzeyi(kalan)
    if len(words) > 1 and words[-1] == "--help" and "--" not in words[:-1] and not (len(words) > 2 and words[-2].startswith("-")):
        return ONAYSIZ, ad
    if alt == "repo" and islem in ("deploy-key", "autolink"):
        alt_is = next((a for a in kalan if not a.startswith("-")), "")
        return (ONAYSIZ if _GH_ESAD.get(alt_is, alt_is) in ("", "list", "view") else PIN), f"{ad} {alt_is}".strip()
    if alt in _GH_OKU_ALT or not islem or islem in _GH_OKU:
        return ONAYSIZ, ad
    if (alt, islem) == ("repo", "create"):
        val_flags = {"-d", "--description", "-h", "--homepage", "-t", "--team", "-p", "--template",
                     "-g", "--gitignore", "-l", "--license", "-s", "--source", "-r", "--remote"}
        flags = []
        i = 0
        while i < len(kalan):
            tok = kalan[i]
            if tok == "--":
                break
            if tok in val_flags:
                i += 2
                continue
            flags.append(tok)
            i += 1
        has_priv = any(a == "--private" or a.lower() == "--private=true" for a in flags)
        has_pub = any(a.split("=", 1)[0] in ("--public", "--internal") and a.lower() not in ("--public=false", "--internal=false") for a in flags)
        return (DUGME if has_priv and not has_pub else PIN), ad
    if (alt, islem) == ("repo", "edit"):
        # Uzun seçenek kısaltması gh'de yoktur (pflag); değer `=` ile bitişik olabilir.
        return (PIN if any(a.split("=", 1)[0] in ("--visibility", "--accept-visibility-change-consequences")
                           for a in kalan) else DUGME), ad
    if (alt, islem) == ("repo", "sync"):
        return (PIN if any(a.split("=", 1)[0] == "--force" for a in kalan) else DUGME), ad
    if (alt, islem) in GH:
        return GH[(alt, islem)], ad
    return (PIN if alt in _GH_PIN_ALT or _GH_PIN_ISLEM.search(islem) else DUGME), ad


# ---------------------------------------------------------------- git push

def _sahip(url: str | None) -> str | None:
    from . import pushgate
    s = pushgate.github_slug(url)
    return s.split("/", 1)[0].lower() if s else None


def izinli_depo(vault: Path | None, depo: str | None) -> bool:
    """`policy.json` içindeki `"onaysiz_yayin": ["sahip/depo"]`: kullanıcının kalıcı yayın izni (sürüm oluşturma, dosya
    ekleme, düzenleme onaysız). `policy.json` korumalıdır; ajan bu listeyi kendi genişletemez."""
    if vault is None or not depo:
        return False
    try:
        liste = gate.load_policy(Path(vault)).get("onaysiz_yayin")
    except Exception:  # noqa: BLE001 — okunamayan politika izin vermez
        return False
    return isinstance(liste, list) and depo.lower() in {str(x).lower() for x in liste}


_YAYIN = frozenset({("release", "create"), ("release", "upload"), ("release", "edit")})


def gh_izinli(words: list[str], cwd: str, vault: Path | None) -> bool:
    """Tek dokunuşluk `gh` işi onaysız yapılabilir mi: kullanıcının kalıcı yayın izni verdiği depoda sürüm ya da kendi
    hesabının deposunda geri alınabilir günlük iş (PR, konu, etiket, yeniden çalıştırma)."""
    from . import githubyaz
    alt, islem, kalan = _gh_ayikla(words)
    if (alt, islem) in _YAYIN:
        # Çözülemeyen sözcük (`"$DOSYA"`) hangi dosyanın gideceğini gizler: kalıcı izin yalnız görünen dosyalar içindir.
        metin = {"-n", "--notes", "-t", "--title"}
        gizli = any(re.search(r"[$`]", a) for k, a in enumerate(kalan) if not (k and kalan[k - 1] in metin)
                    and not a.startswith(("--notes=", "--title=")))
        return not gizli and izinli_depo(vault, githubyaz.gh_etkin_depo(words, cwd))
    secenek = {a.split("=", 1)[0] for a in kalan if a.startswith("-")}
    if islem not in GH_GERI.get(alt, ()) or "--admin" in secenek \
            or islem == "close" and any(a == "--delete-branch" or re.match(r"-[^-cR]*d", a) for a in secenek):
        return False
    kendi = kendi_sahip(vault)
    konum, acik = githubyaz._konum_depo(words), githubyaz.gh_depo_secenegi(words)
    depolar = [konum, acik] if konum and acik else [konum or githubyaz.gh_etkin_depo(words, cwd)]
    return kendi is None or all(d and d.split("/")[-2:][0].lower() == kendi for d in depolar)


def gh_betik_onaysiz(script: str, cwd: str, vault: Path | None) -> bool:
    """Betikteki bütün `gh` çağrıları onaysız düzeyde mi (kapı, yazma işaretini buna göre bırakır ya da kaldırır)?"""
    return all(d == ONAYSIZ and not yasak for d, _ne, yasak, _w in _gh_cagrilari(script, cwd, vault))


_TIRNAKLI_BELGE = r"(?<!<)<<(?!<)-?\s*['\"\\]"


def _gh_stdin(betik: str) -> list[str]:
    """`gh … -F -`nin standart girdisini besleyen sözcükler: borudaki önceki komutlar ve `<` dosyaları; heredoc metni dosya
    değildir. Burada görünmeyen kaynağı (işlev, alt kabuk) `_dolayli_kaynak` yakalar."""
    out: list[str] = []
    satirlar, govdeler = shellgate._strip_heredocs(betik.replace("\\\n", " "))
    for no, satir in enumerate(satirlar):
        for hat in shellgate._sir_pipelines(shellgate._tokens(satir)):
            for i, seg in enumerate(hat):
                soz, girdi = shellgate._fx_split(seg)
                soz = shellgate._unwrap(soz)
                if not soz or shellgate._cmd(soz[0]) != "gh":
                    continue
                once = [x for s in hat[:i] for x in s]
                yazi = [seg[j + 1] for j, x in enumerate(seg[:-1]) if x == "<<<"]
                belge = bool({"<<", "<<-"} & set(seg))
                govde = [re.sub(r"\\(.)", lambda m: {"`": "ˋ", "$": "＄"}.get(m[1], m[0]), x)
                         for x in govdeler.get(no, [])] if belge else []
                out += [*once, *girdi, *_ikame_sozcukleri([*once, " ".join(once), " ".join(yazi), *govde],
                                                          bool(re.search(_TIRNAKLI_BELGE, satir)))]
    return out


# Adı geçse de içeriğini çıktıya taşımayan komutlar.
_OKUMAZ = frozenset({"source", ".", "chmod", "ls", "rm", "touch", "test", "[", "echo", "printf", "cd", "pushd", "mkdir", "stat"})
_GIRDI = re.compile(r"""(?<![<&])<(?![<(&])\s*["']?([^\s;|&<>()"']+)""")
_HAFIZA_OKUR = frozenset({"recall", "show", "card", "recap", "konu", "proposals"})  # çıktısı kasa içeriği olan alt komutlar


def _hafiza_okur(c: list[str], betik: str) -> bool:
    """Komut `bellek recall …` gibi kasa içeriğini basıyor mu (`>/dev/null` hariç)?"""
    alt = next((b for a, b in zip(c[:3], c[1:4]) if shellgate._cmd(a) == "bellek"), "")
    if alt not in _HAFIZA_OKUR:
        return False
    esles = re.findall(rf"\bbellek\S*\s+{alt}\b[^;|\n]*", betik)
    if not esles:
        return True
    return any(not re.search(r">\s*/dev/null", parca) for parca in esles)


def _kasa_deseni(x: str, cwd: str, vault: Path | None) -> bool:
    """`<kasa>/notes/*.md`: desen dosya değildir, önündeki klasöre bakılır."""
    m = re.search(r"[*?\[{]", x)
    if vault is None or not m or x.startswith("-"):
        return False
    ust = os.path.join(cwd, os.path.expanduser(x[:m.start()].rpartition("/")[0] or ("/" if x.startswith("/") else ".")))
    return os.path.isdir(ust) and shellgate._vault_ici(ust, vault)


def _okunan(c: list[str], betik: str) -> list[str]:
    """Komutun içeriğini okuyabileceği dosya adayları."""
    prog = shellgate._cmd(c[0])
    if prog == "bellek":
        return []
    if prog in ("echo", "printf", "ls") and "xargs" in betik:
        return c[1:]  # adı boruyla okuyan komuta geçer
    if prog in _OKUMAZ or prog == "git" and c[1:2] and c[1] in ("add", "rm", "check-ignore", "commit"):
        return []
    if prog in ("cp", "mv", "install", "ln"):
        return c[1:-1]
    return [x for i, x in enumerate(c) if i and c[i - 1] != "--env-file" and not x.startswith("--env-file=")]


def _dolayli_kaynak(betik: str, cagrilar: list, cwd: str, vault: Path | None) -> str | None:
    """Betikte `gh` dışındaki bir komut sır ya da kasa dosyası okuyor mu? İçerik ara dosya, değişken, işlev ya da iç kabukla
    `gh`ye geçebilir; hangi yoldan geçtiği izlenmez, kullanıcıya sorulur (tek dokunuş)."""
    from . import githubyaz
    if vault is not None and any(_hafiza_okur(c, betik) for c, _d in cagrilar):
        return "betik hafıza kaydı okuyor"
    girdi = _GIRDI.findall(betik)
    isler = [(_okunan(c, betik), d or cwd) for c, d in cagrilar if shellgate._cmd(c[0]) != "gh"]
    for soz, d in [*isler, *((girdi, d) for d in dict.fromkeys([cwd, *(d or cwd for _c, d in cagrilar)]))]:
        if any(_kasa_deseni(x, d, vault) for x in soz):
            return "betik kasa dosyalarını okuyor"
        try:
            githubyaz._dosya_denetimi(["", *soz], d, vault)
        except githubyaz.GithubYazError as e:
            return str(e).split(";")[0]
    return None


def _duz_metin(betik: str) -> str:
    """Kabuğun çalıştırmadığı ikame işaretlerini (tek tırnak içi, kaçışlı) benzer karaktere çevirir: markdown metnindeki
    `'dosya `.env` eklendi'` komut sayılmasın. Heredoc'tan sonrasına dokunmaz (gövdede tırnak dengesi yoktur)."""
    out, tirnak, i, n = [], "", 0, len(betik)
    while i < n:
        c, iki = betik[i], betik[i:i + 2]
        if c == "#" and not tirnak and (i == 0 or betik[i - 1] in " \t\n;&|("):
            son = betik.find("\n", i)
            son = n if son < 0 else son
            out.append(betik[i:son])  # yorum: içindeki kesme işareti (`PR'a`) tırnak açmaz
            i = son
            continue
        if tirnak != "'" and c == "\\":
            out.append({"\\`": "ˋ", "\\$": "＄"}.get(iki, iki))
            i += 2
            continue
        if tirnak == "'" and (c == "`" or iki == "$("):
            c = "ˋ" if c == "`" else "＄"
        elif c in "'\"" and tirnak in ("", c):
            tirnak = "" if tirnak else c
        elif not tirnak and iki == "<<" and betik[i + 2:i + 3] != "<" and betik[i - 1:i] != "<":
            return "".join(out) + betik[i:]
        out.append(c)
        i += 1
    return betik if tirnak else "".join(out)  # dengesiz tırnak: hiçbir şey düz metin sayılmaz


def _ikame_sozcukleri(metinler: list[str], tirnakli: bool = False) -> list[str]:
    """Metinlerdeki `$(…)` / ters tırnak ikamelerinin sözcükleri; tırnaklı heredoc'ta (`<<'E'`) ikame yoktur."""
    out: list[str] = []
    for a in metinler if not tirnakli else []:
        if re.search(r"(?<!<)<<(?!<)", a):
            if re.search(_TIRNAKLI_BELGE, a):
                continue
            a = " ".join(f"$({x})" for x in re.findall(r"\$\(([^()<]*)\)", a))
        for m in shellgate._SUBST.findall(a):
            out += shellgate._tokens(m[0] or m[1])
    return out


def _gh_cagrilari(script: str, cwd: str, vault: Path | None) -> list[tuple[str, str, str | None, list[str]]]:
    """Betikteki `gh` çağrıları: (düzey, açıklama, yasak nedeni, sözcükler). Betikte atanan değişkenler açılır
    (`F=.env; gh release upload v1 $F`); yazan çağrının dosyaları sır ve vault denetiminden geçer."""
    from . import githubyaz
    out = []
    for b in shellgate._degisken_ac(script, cwd) if "gh" in script else []:
        cagrilar = shellgate.commands(b, cwd)
        if not any(shellgate._cmd(w[0]) in shellgate.SHELLS | shellgate.INTERPRETERS | {"eval", "xargs", "find", "ssh"} for w, _ in cagrilar):
            b = _duz_metin(b)  # iç içe kabuk yoksa tek tırnaklı metin kod değildir
            cagrilar = shellgate.commands(b, cwd)
        for w, d in cagrilar:
            if shellgate._cmd(w[0]) != "gh":
                continue
            d = d or cwd
            duz, ne = _gh_cagri_duzeyi(w, d, script, vault)
            yasak = None
            if gh_duzeyi(w)[0] != ONAYSIZ:
                # Dosya ikame (`"$(cat .env)"`) ya da boru (`cat .env | gh … -F -`) ile de girebilir.
                ek = _ikame_sozcukleri([*w[1:], " ".join(w[1:])])
                if any(a == "-" or a.endswith("=-") for a in w[1:]):
                    ek += _gh_stdin(b)
                try:
                    githubyaz._dosya_denetimi(["gh", *w[1:]], d, vault)
                    githubyaz._dosya_denetimi(["", *ek], d, vault)
                except githubyaz.GithubYazError as e:
                    yasak = str(e)
                if duz == ONAYSIZ and not yasak and (neden := _dolayli_kaynak(b, cagrilar, cwd, vault)):
                    duz, ne = DUGME, f"{ne} ({neden})"
            out.append((duz, ne, yasak, w))
    return out


def _gh_cagri_duzeyi(w: list[str], cwd: str, script: str, vault: Path | None) -> tuple[str, str]:
    d, ne = gh_duzeyi(w)
    # Betikte kurulan `GH_REPO=…` sözcüklerde görünmez: izin yalnız hedef kesinse geçerli.
    if d == DUGME and "GH_REPO" not in script and gh_izinli(w, cwd, vault):
        d = ONAYSIZ
    return d, ne


def kendi_sahip(vault: Path | None) -> str | None:
    """Kullanıcının GitHub hesabı: vault'un uzağının sahibi (politika dışında ayar gerektirmez)."""
    if vault is None:
        return None
    from . import pushgate
    try:
        return _sahip(pushgate._git(Path(vault), "remote", "get-url", "origin"))
    except Exception:  # noqa: BLE001 — bilinmiyorsa hiçbir depo "kendi" sayılmaz
        return None


def push_duzeyi(top: Path, args: list[str], vault: Path | None) -> tuple[str, str]:
    from . import githubyaz, pushgate
    adresler = pushgate.push_urls(top, args)
    if adresler and all(pushgate._is_local(u) for u in adresler):
        return ONAYSIZ, "git push: yerel uzak"
    if githubyaz.git_push_riskli(args, top):
        return PIN, "git push: zorla, silen ya da ayna gönderim (uzaktaki geçmişi/adı değiştirir)"
    kendi = kendi_sahip(vault)
    if kendi is None:  # kullanıcının hesabı bilinmiyor (vault'un uzağı yok): "başkasının" denemez, gizlilik taraması sürer
        return ONAYSIZ, "git push"
    baska = [u for u in adresler if not pushgate._is_local(u) and _sahip(u) != kendi]
    if adresler and not baska:
        return ONAYSIZ, "git push: kendi hesabının deposu"
    return DUGME, f"git push: başka hesabın deposuna ({', '.join(baska) or 'uzak bilinmiyor'})"


# ---------------------------------------------------------------- silme

def _git_geri_alinir(p: str) -> bool:
    """Yol bir git deposunun İÇİNDE (kökü değil), izlenen ve temiz mi (`git checkout` geri getirir)?"""
    from . import pushgate
    d = os.path.dirname(p)
    if not os.path.isdir(d):
        return False
    try:
        top = pushgate._git(Path(d), "rev-parse", "--show-toplevel")
        if not top or os.path.realpath(p) == os.path.realpath(top):
            return False
        return bool(pushgate._git(Path(d), "ls-files", "--", p)) and \
            pushgate._git(Path(d), "status", "--porcelain", "--ignored", "--", p) == ""
    except Exception:  # noqa: BLE001
        return False


def _deneme_alani(p: str, vault: Path | None) -> bool:
    """Projeler kökünün ya da bir projenin `tmp/` altı: ajanın atılacak deneme klasörleri (S-157; S-166: her projenin
    kendi `tmp/`u da, AGENTS.md'deki kural). İçindeki git deposu da atılabilir. Gerçek yola bakılır: sembolik bağla
    projeler kökünden dışarı çıkan yol sayılmaz."""
    if vault is None:
        return False
    from . import projects
    try:
        kok = os.path.realpath(projects.projects_dir(vault))
    except (OSError, ValueError):
        return False
    gercek = os.path.realpath(p)
    if not gercek.startswith(kok + os.sep):
        return False
    return "tmp" in os.path.relpath(gercek, kok).split(os.sep)[:-1]


_TEST_DIZIN = frozenset({"test", "tests", "deneme"})
_TEST_AD = re.compile(r"(?:test|deneme|tmp|temp)_|tmp[\w.-]*$|.*\.(?:tmp|temp|pyc|swp)$", re.I)


def _atilacak_dosya(p: str) -> bool:
    """Tek dosya silmede sorulmayanlar (S-158): sembolik bağın kendisi, geçici/test adlı dosya, test klasöründeki dosya."""
    d, ad = os.path.split(p)
    return os.path.islink(p) or (".git" not in p.split("/") and (
        _TEST_AD.match(ad) is not None or not _TEST_DIZIN.isdisjoint(d.split("/"))))


def silme_duzeyi(yol: str, neden: str, vault: Path | None = None) -> str:
    """Özyinelemeli silme hedefi (`shellgate.effects` etiketi; `~` ev dizinidir). Hedefi bilinmeyen silme geri alınamaz
    sayılır: otonom mod tek dokunuşu sormadan geçirdiğinden PIN'dir (S-157)."""
    if neden in ("cozulemeyen_hedef", "cihaz_yazma", "vault_silme", "depo_silme", "uzak_silme", "veritabani_silme"):
        return PIN
    p = os.path.normpath(os.path.expanduser(yol))
    if not os.path.isabs(p):
        return PIN
    if os.path.lexists(p) and (_deneme_alani(p, vault) or (neden == "dosya_silme" and _atilacak_dosya(p))):
        return ONAYSIZ
    if not os.path.lexists(p):
        uyan = glob.glob(p)[:200] if any(c in p for c in "*?[") else []
        # Uyan yoksa silinecek bir şey yok; desen çok şeye uyuyorsa tek tek bakılmaz.
        return PIN if len(uyan) >= 200 else en_yuksek(ONAYSIZ, *(silme_duzeyi(y, neden, vault) for y in uyan))
    ev = os.path.normpath(os.path.expanduser("~"))
    if p == ev or ev.startswith(p.rstrip("/") + "/") or ".git" in p.split("/") \
            or os.path.lexists(os.path.join(p, ".git")):
        return PIN
    if p.startswith(ev + "/") and (shellgate.uretilen_alti(p, ev) or f"{ev}/.cache/" in p + "/" and p != f"{ev}/.cache"):
        return ONAYSIZ
    return ONAYSIZ if _git_geri_alinir(p) else PIN


# ---------------------------------------------------------------- betik

# Vault'ta onayla yapılabilen git işleri (`bellek iste`): geçmişi yeniden yazanlar PIN, gönderim hiç yok.
_VAULT_GIT_PIN = frozenset({"reset", "rebase", "filter-branch", "filter-repo", "gc", "prune", "reflog", "update-ref", "clean",
                            "replace", "config", "apply", "am", "pull", "read-tree", "checkout-index", "update-index",
                            "sparse-checkout", "submodule", "remote"})
_VAULT_GIT_YASAK = frozenset({"push"})
# Korumalı vault dosyaları: onay/izin sisteminin kendisi. Diğer korumalı yollar yalnız motor komutuyla değişir.
_GEVSETME = re.compile(r"(^|/)(policy\.json|\.claude(/|$)|\.codex(/|$)|\.opencode(/|$)|opencode\.jsonc?$|\.agents?(/|$)|"
                       r"\.gemini(/|$)|AGENTS\.md|CLAUDE\.md|\.bellek(/|$)|bellek$|\.git/(hooks|config))")


# Dosya değiştiren git işlerinde anlamı bilinen seçenekler; ötekiler (değeri çözülemeyebilir) PIN'dir.
_GIT_SECENEK = frozenset({"--", "-", "-q", "--quiet", "-b", "-c", "--staged", "-S", "--worktree", "-W", "--no-edit", "--ff-only",
                          "--ff", "--no-ff", "-s", "--source", "-r", "--cached", "-f", "--force", "--index", "--detach", "-m",
                          "--message", "--stat", "--no-commit", "-n"})


def _vault_git_duzeyi(words: list[str], vault: Path, dizin: str | None = None) -> tuple[str, str]:
    """Vault'ta tek bir `git` çağrısı → (alt komut, düzey). Tek dokunuş, yalnız izin/kanca/motor dosyasına dokunmayan
    iş içindir: dokunulan yollar git'e sorulur, öğrenilemezse PIN."""
    from . import pushgate
    i, agir = 1, False
    while i < len(words) and words[i].startswith("-"):
        if words[i] == "-C":
            dizin = os.path.join(dizin or str(vault), os.path.expanduser(words[i + 1])) if i + 1 < len(words) else dizin
            i += 2
        elif words[i] in ("-c", "--git-dir", "--work-tree", "--exec-path", "--namespace"):  # başka ayar/depo/program
            i, agir = i + 2, True
        else:
            agir = agir or words[i] not in ("--no-pager", "-P", "--no-optional-locks")
            i += 1
    sub, rest = (words[i], words[i + 1:]) if i < len(words) else ("", [])
    if agir or sub in _VAULT_GIT_PIN:
        return sub, PIN
    if sub not in ("checkout", "switch", "restore", "merge", "cherry-pick", "revert", "stash", "rm", "mv"):
        return sub, DUGME

    def git(*a: str) -> list[str] | None:
        s = pushgate._git(vault, "-c", "core.quotePath=false", *a)
        return None if s is None else [x for x in s.splitlines() if x]
    kaynak = [a.split("=", 1)[1] for a in rest if a.startswith("--source=")]
    if any(a.startswith("-") and a not in _GIT_SECENEK and not a.startswith("--source=") for a in rest) \
            or any(k.startswith("-") for k in kaynak):
        return sub, PIN
    if "-m" in rest or "--message" in rest:
        if sub not in ("merge", "stash"):
            return sub, PIN
        rest = [a for k, a in enumerate(rest) if not (k and rest[k - 1] in ("-m", "--message"))]
    onceki = {"-": "@{-1}"}  # `git checkout -`: önceki dal
    konum = [onceki.get(a, a) for a in rest if a == "-" or not a.startswith("-")]
    if sub == "merge" and not konum:
        konum = ["@{u}"]

    def yol(a: str) -> str:
        """Yolu vault köküne göre yazar; desen ya da git "magic" yolu bütün ağaçtır."""
        if a.startswith(":") or re.search(r"[*?\[]", a):
            return "."
        return os.path.relpath(os.path.join(os.path.realpath(dizin or vault), a), os.path.realpath(vault))
    refler = [a for a in konum if ":" not in a and pushgate._git(vault, "rev-parse", "--verify", "--quiet", a + "^{commit}")]
    yollar = [yol(a) for a in konum if a not in refler]
    listeler: list = []
    if sub == "stash":
        islem = konum[0] if konum else "push"
        if islem in ("pop", "apply"):
            listeler = [git("stash", "show", "--name-only", "--include-untracked", *konum[1:2])]
        elif islem in ("push", "save"):
            listeler = [git("diff", "--name-only", "HEAD")]
        elif islem in ("list", "show"):
            listeler = [[]]
        yollar = []
    elif sub in ("merge", "cherry-pick", "revert"):
        listeler = [git("diff", "--name-only", f"HEAD...{r}") if sub == "merge" else git("show", "--format=", "--name-only", r)
                    for r in refler] + ([None] if yollar else [])
    elif sub in ("rm", "mv"):
        listeler = [git("ls-files", "--", yol(y)) for y in konum]
    else:
        listeler = [git("diff", "--name-only", "--end-of-options", r, "--") for r in [*refler, *kaynak] or ["HEAD"]]
        if yollar and "." not in yollar and not {"-b", "-c"} & set(rest):  # yalnız verilen yollar (ya da altları) değişir
            listeler = [None if l is None else [x for x in l if any(x == y or x.startswith(y + "/") for y in yollar)]
                        for l in listeler]
    if not listeler or any(l is None for l in listeler) or any(_GEVSETME.search(x) for l in [*listeler, yollar] for x in l):
        return sub, PIN
    return sub, DUGME


def degerlendir(script: str, cwd: str, vault: Path | None, hedefler: list[str] | None = None) -> Karar:
    """Betiğin düzeyi: en ağır parçasınınki. Ağ yazımı, root, silme, sızdırma ve korumalı yol ölçütleri kapıyla aynı
    çözümleyicilerden gelir (`shellgate`, `yetki`)."""
    from . import yetki
    k = Karar()
    if not (script or "").strip():
        return k
    if yetki.check(script, ["-"], direct_ok=False)[0]:
        k.ekle(PIN, "root yetkisiyle komut")
    git_cagri: list[tuple[list[str], str | None]] = []
    for w, _d in shellgate.commands(script, cwd):
        ad = shellgate._cmd(w[0])
        if ad == "git":
            git_cagri.append((w, _d))
        if ad in ("pkexec", "run0", "doas", "su"):
            k.ekle(PIN, f"root yetkisiyle komut ({ad})")
    for d, ne, yasak, w in _gh_cagrilari(script, cwd, vault):
        alt = _gh_ayikla(w)[0]
        if yasak:
            k.yasak = yasak
        elif d != ONAYSIZ and alt in GH_YASAK:
            k.yasak = f"`gh {alt}` ({GH_YASAK[alt]}) bu yoldan çalıştırılmaz; kullanıcı kendi terminalinde yapar"
        if d != ONAYSIZ:
            k.ekle(d, ne)
    for top, args in shellgate.push_calls(script, cwd, vault):
        if top is None:
            k.yasak = "gönderilecek depo çözülemedi; `git -C <klasör> push …` biçiminde açık yaz"
            continue
        from . import pushgate
        if not pushgate._in_vault(top, vault):
            d, ne = push_duzeyi(top, args, vault)
            if d != ONAYSIZ:
                k.ekle(d, ne)
    if hedefler is None:
        hedefler = shellgate.write_targets(script, cwd, vault) if vault is not None else []
    for t in hedefler:
        dec = gate.decide(Path(vault), "policy", {"target": t})
        if dec.permit:
            continue
        m = re.search(r"\.git/\((git|gh) ([\w-]+)", t)
        if m and m.group(1) == "gh":
            continue  # yukarıda sınıflandı
        if m:
            sub = m.group(2)
            if sub in _VAULT_GIT_YASAK:
                k.yasak = "vault deposu buradan gönderilmez; `bellek sync` yolundan gider"
            eslesen = [y for a, y in (_vault_git_duzeyi(w, Path(vault), _d or cwd) for w, _d in git_cagri) if a == sub]
            d = en_yuksek(*eslesen) if eslesen else PIN
            k.ekle(d, f"vault deposunda `git {sub}`" + (" (geçmişe ya da izin/kanca dosyasına dokunabilir)" if d == PIN else ""))
            continue
        try:
            rel = os.path.relpath(os.path.realpath(t if os.path.isabs(t) else os.path.join(cwd, t)), os.path.realpath(vault))
        except (OSError, ValueError):
            rel = t
        if rel.replace("\\", "/").endswith(".git/bellek-senkron-hedef.json"):
            k.yasak = ("kasanın gönderim hedefi elle değiştirilmez; kullanıcı kendi terminalinden "
                       "`bellek sync hedef --sabitle` çalıştırır")
        elif _GEVSETME.search(rel):
            k.ekle(PIN, f"bellek'in izin/kanca/motor dosyası değişiyor: {rel}")
        else:
            k.yasak = (f"korumalı vault yolu ({rel}) elle değiştirilmez: kayıt `bellek write`, düzeltme "
                       "`--supersedes`, geri alma `bellek commit --geri-al`")
    for b in shellgate.effects(script, cwd, vault):
        if b["sinif"] == "yikici_silme":
            d = silme_duzeyi(b.get("tam") or b["yol"], b["neden"], vault)
            if d != ONAYSIZ:
                k.ekle(d, {"cihaz_yazma": "aygıta yazma", "uzak_silme": "uzak makinede silme", "dosya_silme": "dosya silme",
                           "veritabani_silme": "veritabanında toplu silme", "cozulemeyen_hedef":
                           "hedefi belirsiz silme (tam yolu yazarsan yeniden değerlendirilir)"}
                       .get(b["neden"], "özyinelemeli silme") + f": {b['yol']}")
        elif b["sinif"] == "disari_gonderim":
            k.ekle(PIN, ("paket herkese açık yayımlanıyor" if b["neden"] == "paket_yayini" else
                         "vault içeriği dışarı gönderiliyor") + f": {b['yol']}")
        else:
            k.ekle(PIN, f"ödeme ya da hesap harcaması: {b['yol']}")
    for b in shellgate.secret_access(script, cwd):
        if b["neden"] == "sizdirma":
            k.ekle(PIN, f"sır dosyası dışarı gönderiliyor: {b['yol']}")
    return k


def _iste_kabuk_guvenli(s: str) -> bool:
    """Tek tırnak dışında `$`/`` ` ``, tüm tırnaklar dışında `;|<>()\\n` ya da tek `&` var mı?"""
    tirnak = ""
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if tirnak == "'":
            if ch == "'":
                tirnak = ""
            i += 1
            continue
        if tirnak == '"':
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                tirnak = ""
            elif ch in "$`":
                return False
            i += 1
            continue
        if ch == "\\" and i + 1 < n:
            i += 2
            continue
        if ch in ("'", '"'):
            tirnak = ch
            i += 1
            continue
        if ch in "$`;|<>()\n" or ch == "#" and (i == 0 or s[i - 1].isspace()):  # `#`: yorumdaki tırnak kabukta açılmaz
            return False
        if ch == "&":
            if i + 1 < n and s[i + 1] == "&" and (i + 2 == n or s[i + 2] != "&"):
                i += 2
                continue
            return False
        i += 1
    return tirnak == ""


def iste_cagrisi(script: str | None, cwd: str, vault: Path) -> bool:
    """Betik TEK bir `bellek iste …` çağrısı mı (önünde yalnız `cd <dizin> &&` olabilir)? Öyleyse
    içindeki komut kapıda ayrıca reddedilmez: motor onu kendisi sınıflandırır ve onayı kendisi sorar. Kabukta önceden
    çalışacak her şey (ikame, yönlendirme, boru, ikinci komut) ve bu vault'unki olmayan program olağan kapıdan geçer."""
    s = (script or "").strip()
    if "iste" not in s:
        return False
    if not _iste_kabuk_guvenli(s):
        return False
    import shlex
    try:
        w = shlex.split(s)
    except ValueError:
        return False
    ham = _ham_sozcukler(s)
    cd_onek = len(w) > 3 and w[0] == "cd" and w[2] == "&&" and len(ham) > 3 and ham[0] == "cd" and ham[2] == "&&"
    if cd_onek:
        cwd = os.path.join(cwd, os.path.expanduser(w[1]))
        w = w[3:]
        ham = ham[3:]
    if "&&" in ham or len(w) < 3 or w[1] != "iste" or "/" not in w[0]:
        return False
    try:
        return os.path.realpath(os.path.join(cwd, os.path.expanduser(w[0]))) == os.path.realpath(Path(vault) / "bellek")
    except OSError:
        return False


def _ham_sozcukler(s: str) -> list[str]:
    """Tırnaklı parçalar `_` yapılmış sözcükler: tırnak dışındaki `&&` işleçleri görülsün."""
    out: list[str] = []
    tirnak = ""
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if tirnak == "'":
            if ch == "'":
                tirnak = ""
            i += 1
        elif tirnak == '"':
            if ch == "\\" and i + 1 < n:
                i += 2
            elif ch == '"':
                tirnak = ""
                i += 1
            else:
                i += 1
        elif ch == "\\" and i + 1 < n:
            out.append("_")
            i += 2
        elif ch in ("'", '"'):
            tirnak = ch
            out.append("_")
            i += 1
        else:
            out.append(ch)
            i += 1
    return "".join(out).replace("&&", " && ").split()


def iste_yonergesi(k: Karar, script: str, vault: Path) -> str:
    """Kapı RET metnine eklenen tek satırlık doğru yol."""
    kanal = "tap Approve" if k.duzey == DUGME else "enter the code sent to them"
    import shlex
    try:
        basit = not re.search(r"[;|&<>$`\n]", script) and shlex.join(shlex.split(script))
    except ValueError:
        basit = None
    from . import secretscan
    komut = basit if basit and len(basit) < 300 and secretscan.redact(basit, level="tam") == basit else "<the same command; quote a compound one as a single argument>"
    from . import otonom
    if otonom.kapsar(k.duzey, vault):
        return (f"bellek gate: route this command through bellek ({ADLAR[k.duzey]}; {'; '.join(k.nedenler)[:400]}). "
                f"Autonomous mode is on: run it from the same folder as "
                f"`{shlex.quote(str(Path(vault) / 'bellek'))} iste --neden \"<why, one sentence>\" -- {komut}` and it runs "
                "at once with no question to the user (no long timeout needed). If it fails, do NOT retry it another way.")
    return (f"bellek gate: blocked. This command needs the user's approval (level: {ADLAR[k.duzey]}; "
            f"{'; '.join(k.nedenler)[:400]}). Ask for it from the same folder: "
            f"`{shlex.quote(str(Path(vault) / 'bellek'))} iste --neden \"<why, one sentence for the user>\" -- {komut}`. The user will "
            f"{kanal} on Telegram and the engine runs it once; allow up to 10 minutes (set the tool timeout to 660000 ms "
            "or run it in the background). If Telegram approval is not set up, give the command to the user in one "
            "```bash block instead. If it is refused, do NOT retry it another way.")

