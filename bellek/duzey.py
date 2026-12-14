"""Üç onay düzeyi (S-144): bir işin onaysız mı, tek dokunuşla mı, PIN'le mi yapılacağının TEK tanımı.

Aynı tablo her yerde geçerlidir: OpenCode, Claude Code ve agy kancası, `bellek iste`, Telegram, masaüstü penceresi.

  onaysiz : okuma, proje içi düzenleme, test, yerel commit, dal işleri, hafıza yazma, senkron, kendi hesabının deposuna
            olağan `git push`, geçici/yeniden üretilebilir dosyaların silinmesi.
  dugme   : geri alınabilir ama geniş etkili: başka hesabın deposuna gönderim, sürüm/iş akışı, resmi depodan paket,
            cihaz ve zamanlayıcı ayarı, commit onayı, vault'ta git işlemi, hedefi çözülemeyen özyinelemeli silme.
  pin     : root komutu, geri alınamaz silme, uzaktaki geçmişi yeniden yazan/silen gönderim, depo silme/devir/görünürlük,
            sır ya da vault içeriğinin dışarı çıkması, ödeme, onay/izin sisteminin kendisini gevşetme.

Kararsız iş tek dokunuşa, geri alınamıyorsa PIN'e düşer. `yasak`: hiçbir onayla bu yoldan yapılmaz (nedeni ve doğru yolu
yazılır). Kabuk çözümlemesi en iyi çabadır (`shellgate`, RESIDUAL-RISK); asıl root sınırı sudoers ve PIN yardımcısıdır.
"""

from __future__ import annotations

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

# Alt komut → düzey. Burada olmayan ama `shellgate._GH_WRITE`ta olan her şey PIN'dir.
GH = {
    ("release", "create"): DUGME, ("release", "upload"): DUGME, ("release", "edit"): DUGME,
    ("repo", "fork"): DUGME, ("repo", "rename"): DUGME, ("repo", "archive"): DUGME, ("repo", "unarchive"): DUGME,
    ("workflow", "run"): DUGME, ("workflow", "enable"): DUGME, ("workflow", "disable"): DUGME,
}
GH_YASAK = {"auth": "hesap oturumu ve belirteç işleri", "codespace": "uzak makine", "alias": "gh'nin kendi ayarı",
            "config": "gh'nin kendi ayarı", "extension": "kod kuran gh eklentisi"}
# Yazan `gh api` yollarında geri alınamayan ya da erişimi değiştiren parçalar.
_API_PIN = re.compile(r"visibility|\bprivate\b|collaborators|/keys|deploy|hooks|secrets|variables|transfer|protection|"
                      r"rulesets|permissions|git/refs|\bforce\b|/installations|/teams|/memberships|/access", re.I)


def _gh_ayikla(words: list[str]) -> tuple[str, str, list[str]]:
    """(`alt`, `işlem`, kalan) — genel `-R/--repo` seçenekleri atlanır."""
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
    if alt == "api":
        return alt, "", words[konum[0] + 1:]
    islem = words[konum[1]] if len(konum) > 1 else ""
    return alt, islem, words[(konum[1] if len(konum) > 1 else konum[0] if konum else 0) + 1:]


def gh_duzeyi(words: list[str]) -> tuple[str, str]:
    """GitHub'a yazan `gh` çağrısının düzeyi ve açıklaması (yazmıyorsa ONAYSIZ)."""
    alt, islem, kalan = _gh_ayikla(words)
    ad = f"gh {alt} {islem}".strip()
    if alt == "api":
        from .githubyaz import _gh_api_yazar_mi, api_yontemi
        if not _gh_api_yazar_mi(kalan):
            return ONAYSIZ, ad
        y = api_yontemi(kalan)
        metin = " ".join(kalan)
        riskli = y == "DELETE" or _API_PIN.search(metin) or re.search(r"\bgraphql\b", metin) \
            or any(a == "--input" or a.startswith("--input=") for a in kalan)
        return (PIN if riskli else DUGME), f"gh api {y}: GitHub'a doğrudan yazan çağrı"
    if islem not in shellgate._GH_WRITE.get(alt, set()) and (alt, islem) not in GH:
        return ONAYSIZ, ad
    if (alt, islem) == ("repo", "create"):
        return (DUGME if "--private" in kalan and "--public" not in kalan else PIN), ad
    if (alt, islem) == ("repo", "edit"):
        # Uzun seçenek kısaltması gh'de yoktur (pflag); değer `=` ile bitişik olabilir.
        return (PIN if any(a.split("=", 1)[0] in ("--visibility", "--accept-visibility-change-consequences")
                           for a in kalan) else DUGME), ad
    if (alt, islem) == ("repo", "sync"):
        return (PIN if any(a.split("=", 1)[0] == "--force" for a in kalan) else DUGME), ad
    return GH.get((alt, islem), PIN), ad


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


def yayin_izinli(words: list[str], cwd: str, vault: Path | None) -> bool:
    if _gh_ayikla(words)[:2] not in _YAYIN:
        return False
    from . import githubyaz
    return izinli_depo(vault, githubyaz.gh_etkin_depo(words, cwd))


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
    _, url = pushgate.resolve_target(top, args)
    if url and pushgate._is_local(url):
        return ONAYSIZ, "git push: yerel uzak"
    if githubyaz.git_push_riskli(args, top):
        return PIN, "git push: zorla, silen ya da ayna gönderim (uzaktaki geçmişi/adı değiştirir)"
    s, kendi = _sahip(url), kendi_sahip(vault)
    if kendi is None:  # kullanıcının hesabı bilinmiyor (vault'un uzağı yok): "başkasının" denemez, gizlilik taraması sürer
        return ONAYSIZ, "git push"
    if s == kendi:
        return ONAYSIZ, "git push: kendi hesabının deposu"
    return DUGME, f"git push: başka hesabın deposuna ({url or 'uzak bilinmiyor'})"


# ---------------------------------------------------------------- silme

_URETILEN = frozenset({"node_modules", "__pycache__", "build", "dist", "target", ".venv", "venv", ".pytest_cache",
                       ".mypy_cache", ".ruff_cache", ".cache", ".tox", ".next", ".turbo", "coverage", "htmlcov", ".eggs",
                       ".gradle", "tmp", "temp"})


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


def silme_duzeyi(yol: str, neden: str) -> str:
    """Özyinelemeli silme hedefi (`shellgate.effects` etiketi; `~` ev dizinidir)."""
    if neden == "cozulemeyen_hedef":
        return DUGME
    if neden == "cihaz_yazma":
        return PIN
    p = os.path.normpath(os.path.expanduser(yol))
    if not os.path.isabs(p):
        return DUGME
    if "*" not in p and not os.path.lexists(p):
        return ONAYSIZ  # silinecek bir şey yok
    ev = os.path.normpath(os.path.expanduser("~"))
    if p == ev or ev.startswith(p.rstrip("/") + "/") or ".git" in p.split("/") \
            or os.path.lexists(os.path.join(p, ".git")):
        return PIN
    parca = [x for x in p.split("/") if x]
    if p.startswith(ev + "/") and (parca[-1] in _URETILEN or f"{ev}/.cache/" in p + "/" and p != f"{ev}/.cache"):
        return ONAYSIZ
    return ONAYSIZ if _git_geri_alinir(p) else PIN


# ---------------------------------------------------------------- betik

# Vault'ta onayla yapılabilen git işleri (`bellek iste`): geçmişi yeniden yazanlar PIN, gönderim hiç yok.
_VAULT_GIT_PIN = frozenset({"reset", "rebase", "filter-branch", "filter-repo", "gc", "prune", "reflog", "update-ref", "clean",
                            "replace"})
_VAULT_GIT_YASAK = frozenset({"push"})
# Korumalı vault dosyaları: onay/izin sisteminin kendisi. Diğer korumalı yollar yalnız motor komutuyla değişir.
_GEVSETME = re.compile(r"(^|/)(policy\.json|\.claude(/|$)|\.codex(/|$)|\.opencode(/|$)|opencode\.jsonc?$|\.agents?(/|$)|"
                       r"\.gemini(/|$)|AGENTS\.md|CLAUDE\.md|\.bellek(/|$)|bellek$|\.git/(hooks|config))")


def degerlendir(script: str, cwd: str, vault: Path | None, kopru, hedefler: list[str] | None = None) -> Karar:
    """Betiğin düzeyi: en ağır parçasınınki. Ağ yazımı, root, silme, sızdırma ve korumalı yol ölçütleri kapıyla aynı
    çözümleyicilerden gelir (`shellgate`, `yetki`). `kopru`: ajan kancası denetimi (`hosts.bridgegate.check`); çekirdek host
    modülünü içe aktarmadığı için çağıran verir (D11)."""
    from . import yetki
    k = Karar()
    if not (script or "").strip():
        return k
    if yetki.check(script, ["-"], direct_ok=False)[0]:
        k.ekle(PIN, "root yetkisiyle komut")
    for w, _d in shellgate.commands(script, cwd):
        ad = shellgate._cmd(w[0])
        if ad in ("pkexec", "run0", "doas", "su"):
            k.ekle(PIN, f"root yetkisiyle komut ({ad})")
        elif ad == "gh":
            d, ne = gh_duzeyi(w)
            # Betikte kurulan `GH_REPO=…` sözcüklerde görünmez: kalıcı izin yalnız hedef kesinse geçerli.
            if d == DUGME and "GH_REPO" not in script and yayin_izinli(w, _d or cwd, vault):
                d = ONAYSIZ
            if d != ONAYSIZ:
                alt = _gh_ayikla(w)[0]
                if alt in GH_YASAK:
                    k.yasak = f"`gh {alt}` ({GH_YASAK[alt]}) bu yoldan çalıştırılmaz; kullanıcı kendi terminalinde yapar"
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
                k.yasak = "vault deposu buradan gönderilmez; `bellek senkron` yolundan gider"
            k.ekle(PIN if sub in _VAULT_GIT_PIN else DUGME, f"vault deposunda `git {sub}`")
            continue
        try:
            rel = os.path.relpath(os.path.realpath(t if os.path.isabs(t) else os.path.join(cwd, t)), os.path.realpath(vault))
        except (OSError, ValueError):
            rel = t
        if _GEVSETME.search(rel):
            k.ekle(PIN, f"bellek'in izin/kanca/motor dosyası değişiyor: {rel}")
        else:
            k.yasak = (f"korumalı vault yolu ({rel}) elle değiştirilmez: kayıt `bellek write`, düzeltme "
                       "`--supersedes`, geri alma `bellek commit --geri-al`")
    kanca = kopru(hedefler, cwd, shell=True, ti={"command": script}, tool="Bash", script=script)
    if kanca:
        k.ekle(PIN, f"ajan kancası/izin dosyası değişiyor ({kanca})")
    for b in shellgate.effects(script, cwd, vault):
        if b["sinif"] == "yikici_silme":
            d = silme_duzeyi(b.get("tam") or b["yol"], b["neden"])
            if d != ONAYSIZ:
                k.ekle(d, f"özyinelemeli silme: {b['yol']}" if b["neden"] != "cihaz_yazma" else f"aygıta yazma: {b['yol']}")
        elif b["sinif"] == "disari_gonderim":
            k.ekle(PIN, f"vault içeriği dışarı gönderiliyor: {b['yol']}")
        else:
            k.ekle(PIN, f"ödeme ya da hesap harcaması: {b['yol']}")
    for b in shellgate.secret_access(script, cwd):
        if b["neden"] == "sizdirma":
            k.ekle(PIN, f"sır dosyası dışarı gönderiliyor: {b['yol']}")
    return k


def iste_cagrisi(script: str | None, cwd: str, vault: Path) -> bool:
    """Betik TEK bir `bellek iste …` / `bellek github-yaz …` çağrısı mı (önünde yalnız `cd <dizin> &&` olabilir)? Öyleyse
    içindeki komut kapıda ayrıca reddedilmez: motor onu kendisi sınıflandırır ve onayı kendisi sorar. Kabukta önceden
    çalışacak her şey (ikame, yönlendirme, boru, ikinci komut) ve bu vault'unki olmayan program olağan kapıdan geçer."""
    s = (script or "").strip()
    if "iste" not in s and "github-yaz" not in s:
        return False
    # Tek tırnak dışında ikame/yönlendirme/ayraç: kabuk komutu değiştirir ya da ek iş yapar.
    disi = re.sub(r"'[^']*'", "", s)
    if re.search(r"\$|`", disi) or re.search(r"[;|<>()\n]|&(?!&)|(?<!&)&(?=&&)", re.sub(r'"(?:\\.|[^"\\])*"', "", disi).replace("&&", "")):
        return False
    import shlex
    try:
        w = shlex.split(s)
    except ValueError:
        return False
    if len(w) > 3 and w[0] == "cd" and w[2] == "&&":
        cwd = os.path.join(cwd, os.path.expanduser(w[1]))
        w = w[3:]
    if "&&" in [x for x in _ham_sozcukler(s)][3:] or len(w) < 3 or w[1] not in ("iste", "github-yaz") or "/" not in w[0]:
        return False
    try:
        return os.path.realpath(os.path.join(cwd, os.path.expanduser(w[0]))) == os.path.realpath(Path(vault) / "bellek")
    except OSError:
        return False


def _ham_sozcukler(s: str) -> list[str]:
    """Tırnaklı parçalar `_` yapılmış sözcükler: tırnak dışındaki `&&` işleçleri görülsün."""
    return re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", "_", s).replace("&&", " && ").split()


def iste_yonergesi(k: Karar, script: str, vault: Path) -> str:
    """Kapı RET metnine eklenen tek satırlık doğru yol."""
    kanal = "tap Approve" if k.duzey == DUGME else "enter the PIN"
    import shlex
    try:
        basit = not re.search(r"[;|&<>$`\n]", script) and shlex.join(shlex.split(script))
    except ValueError:
        basit = None
    from . import secretscan
    komut = basit if basit and len(basit) < 300 and secretscan.redact(basit, level="tam") == basit else "<the same command; quote a compound one as a single argument>"
    return (f"bellek gate: blocked. This command needs the user's approval (level: {ADLAR[k.duzey]}; "
            f"{'; '.join(k.nedenler)[:400]}). Ask for it from the same folder: "
            f"`{shlex.quote(str(Path(vault) / 'bellek'))} iste --neden \"<why, one sentence for the user>\" -- {komut}`. The user will "
            f"{kanal} on the screen or on Telegram and the engine runs it once; allow up to 10 minutes (set the tool "
            "timeout to 660000 ms or run it in the background). If it is refused, do NOT retry it another way.")

