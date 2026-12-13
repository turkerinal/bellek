"""Kapı: dört eksen, fail-closed (D7), her karar `policy_sha256` taşır (D9).

Politika = `constants.CONSTANTS` + vault'taki `policy.json` + şema sürümü. Hash bu
üçünün kanonik JSON'undan çıkar; sürüm etiketi değil içerik özeti (A10).

Uygulanan politika dosya ile `DEFAULT_POLICY`'nin BİRLEŞİMİDİR (`effective_policy`): dosya koruma
EKLEYEBİLİR, kaldıramaz; bir ekseni sıkılaştırabilir, gevşetemez. Bash ile `policy.json`'dan girdi
silmek korumayı kaldırmaz (fail-closed, D7). Hash uygulanan politikanın özetidir (D9): kararı
yeniden üretmek için gereken şey odur.

Bu modül YAPMAZ: dosya yazmaz, kayıt doğrulamaz; yalnız karar verir.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import sys
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from . import SCHEMA_VERSION
from . import constants as C
from . import secretscan

_PLATFORM = sys.platform  # testler macOS dalını bununla sınar


def _nfc(s: str) -> str:
    return unicodedata.normalize("NFC", s)

AXES = ("external_comm", "payment", "destructive", "policy")
LOG_PATH_MAX = 300
_LINE_BREAK = re.compile(r"[\r\n\x85\u2028\u2029]")


def safe_log_path(path: str, max_len: int = LOG_PATH_MAX) -> str:
    """Kapı günlüğüne yazılacak `path` alanını güvenli biçime indirger: yalnız ilk satır, kontrol
    karakterleri ayıklanır, `secretscan` ile maskelenir ve en çok `max_len` karakter tutulur."""
    if not isinstance(path, str) or not path:
        return "-"
    first = _LINE_BREAK.split(path, maxsplit=1)[0]
    cleaned = "".join(ch for ch in first if ord(ch) >= 32 and ord(ch) != 127 and not (0x80 <= ord(ch) <= 0x9F))
    redacted = secretscan.redact(cleaned, level="tam", replacement="[GIZLI]")
    if max_len > 0 and len(redacted) > max_len:
        redacted = redacted[:max_len]
    return redacted if redacted.strip() else "-"

# Freni kesen dosyalar korumalıdır. Vault-göreli glob. `notes/**` ve `proposals/**`
# authored ve değişmezdir (D14): ajanın Edit/Write aracıyla dokunması da engellenir;
# yazma yalnız `bellek write` üzerinden olur. Host eklenti dizinleri (`.pi`, `.omp`, `.hermes` dahil) her
# oturumda kod çalıştırır; motorun yazdığı skill'ler (`bellek*`) ajana talimattır; `.git/**` (kancalar,
# yapılandırma) git'te görünmez ve kod çalıştırma yoludur. `pinned/**` bilerek YOKTUR: ajan Core/Threads/
# Last-Session'ı günceller; değişiklik tur sonunda bildirilir (hosts/hook.py `_pinned_note`).
DEFAULT_POLICY = {
    "protected": [
        ".", "policy.json", "AGENTS.md", "CLAUDE.md", "GEMINI.md", "bellek",
        "notes/**", "projects/**", "proposals/**", "skills/**", "log/**", "current/**", ".bellek/motor/**", ".bellek/motor.prev/**", ".bellek/motor.bad/**", ".bellek/serve-token",
        ".bellek/skill-baseline.json",  # skill sapma baseline'ı: ajan kendi değişikliğini "kabul" ettiremesin
        ".claude/settings*.json", ".codex/**", ".opencode/**", ".gemini/**", ".kiro/**", ".agents/hooks.json",
        ".pi/**", ".omp/**", ".hermes/**", ".claude/skills/bellek*/**", ".agents/skills/bellek*/**", ".git/**",
        ".index/**", ".locks/**",
        # Oturum başında kod çalıştıran / talimat enjekte eden diğer proje kökü yapılandırmaları (S-74):
        ".mcp.json", "opencode.json", ".claude/commands/**", ".claude/agents/**",
    ],
    "rules": {
        "external_comm": "deny",
        "payment": "deny",
        "destructive": "deny",
        "policy": "protected_paths",
    },
}


@dataclass(frozen=True)
class Decision:
    permit: bool
    axis: str
    reason: str
    policy_sha256: str


# Eksen kurallarının sıkılık sırası. Tanımsız eksen ve bilinmeyen kural `decide_with`'te RET'tir:
# en sıkı sayılır, varsayılanla değiştirilmez (değiştirmek gevşetmek olurdu).
_STRICTNESS = {"allow": 0, "protected_paths": 1, "deny": 2}


def _strictness(rule) -> int:
    return _STRICTNESS.get(rule, 3) if isinstance(rule, str) else 3


def load_policy_file(vault: Path) -> dict | None:
    """`policy.json`'un kendisi (birleşimsiz); dosya yoksa None. doctor/update farkı bununla görür."""
    p = Path(vault) / "policy.json"
    if not p.exists():
        return None
    pol = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(pol, dict) or not isinstance(pol.get("protected"), list) or not isinstance(pol.get("rules"), dict):
        raise ValueError("policy.json şeması bozuk")
    return pol


def effective_policy(pol: dict) -> dict:
    """Dosya ∪ varsayılan: varsayılan korumalar (kendi sırasıyla) + dosyanın fazladan girdileri (dosya
    sırasıyla); her eksende dosyanın kuralı ile varsayılandan sıkı olanı. Sıra karara etki etmez; kanonik
    sıra hash'i uygulanan korumaya bağlar: varsayılan dosya ile girdisi silinmiş dosya aynı politikayı
    uygular, aynı `policy_sha256`'yı taşır. İdempotenttir."""
    prot = list(DEFAULT_POLICY["protected"])
    prot += [x for x in dict.fromkeys(pol.get("protected", [])) if isinstance(x, str) and x not in prot]
    rules = dict(pol.get("rules") or {})
    for axis, default in DEFAULT_POLICY["rules"].items():
        if axis not in rules or _strictness(rules[axis]) < _strictness(default):
            rules[axis] = default
    return {**pol, "protected": prot, "rules": rules}


def policy_gaps(pol: dict | None) -> dict:
    """Dosyanın varsayılandan eksik/gevşek yanları: {"missing": [...], "looser": {eksen: (dosya, varsayılan)}}.
    Eksik eksen `looser` içinde `(None, varsayılan)` olarak raporlanır.
    Kullanıcının EKLEDİĞİ korumalar ve sıkılaştırdığı eksenler fark sayılmaz."""
    if pol is None:
        return {"missing": [], "looser": {}}
    have = set(x for x in pol.get("protected", []) if isinstance(x, str))
    rules = pol.get("rules") or {}
    looser = {a: (rules.get(a), d) for a, d in DEFAULT_POLICY["rules"].items()
              if a not in rules or _strictness(rules[a]) < _strictness(d)}
    return {"missing": [x for x in DEFAULT_POLICY["protected"] if x not in have], "looser": looser}


def load_policy(vault: Path) -> dict:
    pol = load_policy_file(vault)
    return DEFAULT_POLICY if pol is None else effective_policy(pol)


def policy_sha256_of(policy: dict) -> str:
    blob = json.dumps({"constants": {k: v["value"] for k, v in C.CONSTANTS.items()},
                       "policy": policy, "schema": SCHEMA_VERSION},
                      ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def policy_sha256(vault: Path) -> str:
    return policy_sha256_of(load_policy(vault))


def _norm_rel(vault: Path, target: str) -> str | None:
    """Hedef yolu vault-göreli POSIX biçimine çevirir; vault dışındaysa None. Sembolik bağ ve `..`
    çözülür. Harf duyarsız dosya sisteminde vault'un KENDİ yolu da harf katlanarak karşılaştırılır:
    `/x/VAULT/notes/a.md` vault dışı sayılmaz (`resolve` harfi düzeltmez)."""
    vault = Path(vault).resolve()
    t = Path(target)
    if not t.is_absolute():
        t = vault / t
    try:
        t = t.resolve()
    except (ValueError, OSError, RuntimeError) as e:  # NUL baytı, döngü...: "vault dışı" DEĞİL, çözümlenemez
        raise ValueError(f"yol çözümlenemedi: {type(e).__name__}") from None
    try:
        return t.relative_to(vault).as_posix()
    except ValueError:
        pass
    # macOS (APFS/HFS+) adın Unicode biçimine duyarsızdır: `Çalışma` NFC ve NFD yazımı aynı dizindir. Ajan NFD
    # yol verirse (`resolve` biçimi düzeltmez) vault dışı sayılıp korumalı dosya geçerdi; parçalar NFC'ye indirilir.
    # Linux ve Windows (NTFS) biçime duyarlıdır: orada iki yazım iki ayrı addır, davranış değişmez.
    nf, ci = _PLATFORM == "darwin", case_insensitive_fs(vault)
    if not (nf or ci):
        return None
    def key(x: str) -> str:
        x = _nfc(x) if nf else x
        return x.casefold() if ci else x
    vp, tp = vault.parts, t.parts
    if len(tp) >= len(vp) and [key(x) for x in tp[:len(vp)]] == [key(x) for x in vp]:
        rest = Path(*tp[len(vp):]).as_posix() if len(tp) > len(vp) else "."
        return _nfc(rest) if nf else rest
    return None


def inside_vault(vault: Path, target: str) -> bool:
    """Hedef vault içine mi çözülüyor? Kapının yol ayrımının tek kaynağı (`decide_with`, `decide`'ın bozuk
    politika yolu ve kancanın `fail_closed`'ı aynı çözümlemeyi kullanır). Göreli hedef vault'a göredir."""
    try:
        return _norm_rel(vault, target) is not None
    except ValueError:
        return True  # çözümlenemeyen yol vault dışı sayılmaz (fail-closed)


def case_insensitive_fs(vault: Path) -> bool:
    """Vault işaret dosyası büyük harfle de bulunuyorsa dosya sistemi harf duyarsızdır (macOS,
    Windows varsayılanı). Orada `NOTES/x.md` = `notes/x.md`; kapı bunu da korumalıdır. Linux'ta
    duyarlı kalır: kullanıcının kendi `Projects/` klasörü `projects/**` sayılmaz."""
    v = Path(vault)
    return (v / ".bellek-vault").exists() and (v / ".BELLEK-VAULT").exists()


def _matches(rel: str, patterns: list[str], fold: bool = False) -> bool:
    # Yol ve kalıp aynı Unicode biçiminde karşılaştırılır (NFC): NFD `notlar/çalışma.md` NFC kalıbı atlamaz.
    rel, patterns = _nfc(rel), [_nfc(p) for p in patterns]
    if fold:
        rel = rel.casefold()
        patterns = [p.casefold() for p in patterns]
    for pat in patterns:
        if pat.endswith("/**"):
            if _under(rel, pat[:-3]):
                return True
        elif fnmatch.fnmatchcase(rel, pat):
            return True
    return False


def _under(rel: str, base: str) -> bool:
    """`base/**`: `base` ya da altı. Taban joker taşıyorsa (`.claude/skills/bellek*`) parça parça eşlenir:
    `*` bir yol parçasının dışına taşmaz (`.claude/skills/x/bellek` eşleşmez)."""
    if not any(ch in base for ch in "*?["):
        return rel == base or rel.startswith(base + "/")
    want, have = base.split("/"), rel.split("/")
    return len(have) >= len(want) and all(fnmatch.fnmatchcase(h, w) for h, w in zip(have, want))


def decide_with(policy: dict, vault: Path, axis: str, request: dict) -> Decision:
    """Saf karar fonksiyonu: aynı politika + aynı girdi → aynı karar (Ö7). Verilen politika da
    varsayılanla birleştirilir: doğrudan çağıran da korumayı gevşetemez."""
    policy = effective_policy(policy)
    h = policy_sha256_of(policy)
    if axis not in AXES:
        return Decision(False, axis, "unknown_axis", h)
    rule = policy["rules"].get(axis)
    if rule == "deny" or rule is None:
        return Decision(False, axis, "axis_denied" if rule else "no_rule", h)
    if rule == "allow":
        return Decision(True, axis, "axis_allowed", h)
    if rule == "protected_paths":
        target = request.get("target")
        if not isinstance(target, str) or not target:
            return Decision(False, axis, "no_target", h)
        try:
            rel = _norm_rel(vault, target)
        except ValueError:
            return Decision(False, axis, "unresolvable_path", h)
        if rel is None:
            return Decision(True, axis, "outside_vault", h)
        if _matches(rel, policy["protected"], fold=case_insensitive_fs(vault)):
            if request.get("human") is True:
                return Decision(True, axis, "human_override", h)
            return Decision(False, axis, f"protected:{rel}", h)
        return Decision(True, axis, "not_protected", h)
    return Decision(False, axis, f"unknown_rule:{rule}", h)


def decide(vault: Path, axis: str, request: dict) -> Decision:
    """Politika okunamazsa/bozuksa da karar `deny`'dir (fail-closed, Ö6). Tek ayrım: `policy` ekseninde
    hedefi KESİN olarak vault dışına çözülen istek geçer. Kapı vault'un dosyalarını korur; bozuk bir
    `policy.json` kullanıcının başka projelerdeki düzenlemelerini kilitlemez. Vault içi hedef (korumalı
    olsun olmasın), hedefsiz istek ve çözümlenemeyen yol RET kalır: hangi yolun korunduğu bilinmiyor."""
    try:
        policy = load_policy(vault)
    except (OSError, ValueError) as e:
        target = request.get("target") if axis == "policy" else None
        try:
            outside = isinstance(target, str) and bool(target) and not inside_vault(vault, target)
        except Exception:  # noqa: BLE001 — yol çözümlenemedi: dışarıda olduğu kesin değil, RET
            outside = False
        if outside:
            return Decision(True, axis, "outside_vault", "unavailable")
        return Decision(False, axis, f"policy_error:{type(e).__name__}", "unavailable")
    return decide_with(policy, vault, axis, request)
