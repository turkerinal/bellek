"""Commit'e girecek dosyaların gizli bilgi taraması (denetim bulgusu 10). Git'e dokunmaz: içeriği vcs verir.

Motorun her commit'i (tur sonu, `bellek write`, `bellek commit`, oturum sonu) `git add -A` ile çalışma
ağacındaki her şeyi alır; vault'a Bash ile bırakılan `.env`, anahtar dosyası ya da belirteç içeren not
tarama olmadan tarihe girerdi (push edilirse geçmişten silmek zordur). Kurallar:

- Taranan: YENİ dosyanın tamamı, DEĞİŞMİŞ dosyanın yalnız eklenen satırları (tabanda olmayan satırlar).
  Değişmiş dosyanın tamamı taranırsa bilerek onaylanmış (commit edilmiş) bir değer dosyaya her dokunuşta
  yeniden alarm verirdi. Günlük (`log/**`) yalnız eklenir: eklenen kuyruk taranır.
- Ad: `id_rsa`, `*.pem`, `*.key`, `.env*`, `*.p12`, `credentials*.json` gibi adı tehlikeli YENİ dosya içerik
  ne olursa olsun (ikili de olsa) alınmaz. Şablon `.env.example` ad kuralından muaftır, içeriği taranır.
- İkili dosya (ilk 8000 baytta NUL, git'in ölçütü) içerikçe taranmaz; ad kuralı yine uygulanır. UTF-16 metin
  (Windows PowerShell'in varsayılan çıktısı; NUL taşır) ikili sayılmaz: çözülüp taranır.
- Boyut: `MAX_BYTES` üstündeki dosya taranmaz ve commit'e ALINMAZ (fail-closed); Stop oturumda bir kez bildirir,
  doctor uyarır. Bilerek tutulacaksa `.gitignore` ya da `bellek commit --onayla <yol>`.
- Kesinlik: elle yazılan yüzey (`pinned/**`) ve adı tehlikeli dosya bütün desenlerle ("tam"), geri kalan her şey
  (kaynak kod, belge, motorun yazdığı notes/log/current/proposals) yalnız biçimli belirteçlerle ("kesin")
  taranır. Motorun dosyaları yazımda zaten taranmıştır; burada ucuz ikinci savunmadır (Bash ile sonradan
  eklenen içerik).
Sonuç desen adı/neden taşır, gizli değerin kendisini asla taşımaz.
"""

from __future__ import annotations

import fnmatch

from . import secretscan

MAX_BYTES = 1 << 20
BINARY_PROBE = 8000
UNSCANNED = "not scanned"
_NAME_EXACT = ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519", "id_ecdsa_sk", "id_ed25519_sk", ".netrc", ".pgpass",
               ".git-credentials", ".htpasswd", "credentials", ".npmrc", ".pypirc", "kubeconfig", "terraform.tfstate",
               "terraform.tfstate.backup", "secrets.json", "secrets.yml", "secrets.yaml", "token.json")
_NAME_GLOBS = ("*.pem", "*.key", "*.p12", "*.pfx", "*.jks", "*.keystore", "*.kdbx", "*.ppk", ".env", ".env.*",
               "credentials*.json", "client_secret*.json", "service-account*.json", "*.tfvars", "*.p8", "*.gpg")
_ENV_TEMPLATES = (".env.example", ".env.sample", ".env.template", ".env.dist")
HAND_WRITTEN = ("pinned/",)


def dangerous_name(rel: str) -> str | None:
    """Adı gizli anahtar/kimlik dosyasına benziyorsa eşleşen kural, değilse None (harf duyarsız)."""
    name = rel.rsplit("/", 1)[-1].lower()
    if name in _ENV_TEMPLATES:
        return None
    if name in _NAME_EXACT:
        return name
    return next((g for g in _NAME_GLOBS if fnmatch.fnmatchcase(name, g)), None)


def level_for(rel: str) -> str:
    return "tam" if rel.startswith(HAND_WRITTEN) or dangerous_name(rel) else "kesin"


def is_binary(data: bytes) -> bool:
    return b"\0" in data[:BINARY_PROBE]


def utf16_text(data: bytes) -> str | None:
    """UTF-16 metin ise çözülmüş hâli, değilse None. Windows PowerShell 5.1'de `>` yönlendirmesi ve `Out-File`
    varsayılan olarak UTF-16 yazar: her ASCII karakterin yanında NUL olduğundan dosya "ikili" sayılır ve içindeki
    belirteç hiç taranmazdı. BOM ya da (BOM'suz) çift/tek konumlarda yoğun NUL deseni UTF-16 sayılır."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        enc = "utf-16"
    else:
        probe = data[:BINARY_PROBE]
        half = len(probe) // 2
        if half < 2:
            return None
        tek, cift = probe[1::2].count(0), probe[0::2].count(0)
        if tek >= 0.9 * half and cift <= 0.05 * half:
            enc = "utf-16-le"
        elif cift >= 0.9 * half and tek <= 0.05 * half:
            enc = "utf-16-be"
        else:
            return None
    return data.decode(enc, "replace")


def unscanned(reason: str) -> bool:
    """Neden "taranamadı" sınıfında mı (boyut/okuma): doctor bunları HATA değil uyarı sayar."""
    return UNSCANNED in reason


def oversize(size: int) -> str:
    return f"{size // 1024} KiB, above the {MAX_BYTES // 1024} KiB limit; {UNSCANNED}"


def added_text(cur: bytes, base: bytes | None) -> str:
    """Tabanda olmayan satırlar (taban yoksa hepsi). Yer değiştiren satır eklenmiş sayılmaz: o içerik
    zaten tarihtedir."""
    text = cur.decode("utf-8", "replace")
    if base is None:
        return text
    old = set(base.decode("utf-8", "replace").splitlines())
    return "\n".join(ln for ln in text.splitlines() if ln not in old)


def reason(rel: str, data: bytes, *, new: bool, base: bytes | None = None, tail: bool = False) -> str | None:
    """Dosyanın commit'e alınmaması için neden ya da None. `tail`: `data` zaten eklenen kısımdır (günlük)."""
    binary = is_binary(data)
    named = dangerous_name(rel) if (new or binary) else None
    if named:
        return f"the name looks like a secret key/credential file ({named})"
    if binary:
        u16 = utf16_text(data)
        if u16 is None:
            return None
        if not (tail or new) and base is not None:
            b16 = utf16_text(base)
            old = set((b16 if b16 is not None else base.decode("utf-8", "replace")).splitlines())
            u16 = "\n".join(ln for ln in u16.splitlines() if ln not in old)
        hits = secretscan.scan(u16, level=level_for(rel))
        return f"pattern (UTF-16): {', '.join(hits)}" if hits else None
    text = data.decode("utf-8", "replace") if tail or new else added_text(data, base)
    hits = secretscan.scan(text, level=level_for(rel))
    return f"pattern: {', '.join(hits)}" if hits else None
