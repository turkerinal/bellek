"""Kayda girmeden önce gizli bilgi taraması (deterministik, regex).

Eşleşme kaydı REDDEDER (kod `secret_detected`); sessizce maskeleyip yazmaz, çünkü
maskeli kayıt "bir şey saklandı" bilgisini kaybettirir. Kullanıcı gizli bilgiyi
bilerek tutmak istiyorsa hafıza yanlış yerdir.

Kapsam: `scan_record` diske yazılacak kaydın BÜTÜN dize değerlerini (meta özyinelemeli,
iç içe dict/list dahil, ve gövde) tarar; yeni eklenen alan kendiliğinden kapsanır.
Sonuç alan yolunu ve desen adını verir, gizli değerin kendisini asla taşımaz.

Kesinlik düzeyi (`level`): "tam" bütün desenler (kayıt yazımı, pinned), "kesin" yalnız biçimli belirteçler
(önek + uzunluk/alfabe: özel anahtar başlığı, AWS, GitHub, Anthropic, OpenAI, Slack, Google, JWT, npm, GitLab, HuggingFace, Stripe, PyPI, Telegram). Sezgisel
desenler (`password_assign`, `url_credentials`, `password_phrase`, `pin_code`, `random_token`) doğal dildeki kayıtta yerindedir ama kaynak
kodda, test verisinde ve örnek belgede (`postgres://user:password@localhost`, `token = os.environ[...]`)
bolca yanlış alarm üretir; tur sonu dosya taraması (filescan) onları yalnız elle yazılan yüzeyde kullanır.
"""

from __future__ import annotations

import re

class _Checked:
    """Sağlama toplamı doğrulanan sayı deseni (kimlik/IBAN/kart): regex adayı bulur, `ok` doğrular, varsa `veto`
    (metin, eşleşme) bağlama bakıp adayı düşürür. `re.Pattern` gibi `search` ve `sub` sunar (gizlilik, hatarapor ve
    maskeleme aynı arayüzü kullanır)."""

    def __init__(self, rx: "re.Pattern[str]", ok, veto=None):
        self.rx, self.ok, self.veto = rx, ok, veto

    def _hit(self, m: "re.Match[str]") -> bool:
        return self.ok(m.group(0)) and not (self.veto and self.veto(m.string, m))

    def finditer(self, text: str):
        return (m for m in self.rx.finditer(text) if self._hit(m))

    def search(self, text: str):
        return next(self.finditer(text), None)

    def sub(self, repl, text: str):
        def one(m):
            if not self._hit(m):
                return m.group(0)
            return repl(m) if callable(repl) else repl
        return self.rx.sub(one, text)


def _digits(s: str) -> str:
    return "".join(c for c in s if c.isdigit())


def _tckn_ok(s: str) -> bool:
    """T.C. kimlik numarası: 11 hane, ilki 0 değil, 10. ve 11. hane sağlama kuralı."""
    d = [int(c) for c in s]
    if len(d) != 11 or d[0] == 0:
        return False
    return (sum(d[0:9:2]) * 7 - sum(d[1:8:2])) % 10 == d[9] and sum(d[:10]) % 10 == d[10]


def _iban_ok(s: str) -> bool:
    """IBAN: 15-34 karakter, mod 97 = 1 (ISO 13616)."""
    c = s.replace(" ", "")
    if not 15 <= len(c) <= 34:
        return False
    rot = c[4:] + c[:4]
    return int("".join(str(int(ch, 36)) for ch in rot)) % 97 == 1


def _luhn_ok(d: str) -> bool:
    tot = 0
    for i, ch in enumerate(reversed(d)):
        n = int(ch)
        if i % 2:
            n = n * 2 - 9 if n > 4 else n * 2
        tot += n
    return tot % 10 == 0


# Kart ağları: (önek aralığı, uzunluklar). Rastgele Luhn tutan bir sayının hem bir ağın önekine hem o ağın
# uzunluğuna uyması gerekir: 15-19 hanelik her Luhn sayısını kart saymak yanlış alarm üretiyordu.
_CARD_NETS = (
    ((4, 4), (16, 19)),                          # Visa
    ((51, 55), (16,)), ((2221, 2720), (16,)),    # Mastercard
    ((34, 34), (15,)), ((37, 37), (15,)),        # American Express
    ((2200, 2204), (16, 17, 18, 19)),            # Mir
    ((3528, 3589), (16, 17, 18, 19)),            # JCB
    ((300, 305), (16, 17, 18, 19)), ((36, 36), (15, 16, 17, 18, 19)), ((38, 39), (16, 17, 18, 19)),  # Diners
    ((6011, 6011), (16, 17, 18, 19)), ((644, 649), (16, 17, 18, 19)), ((65, 65), (16, 17, 18, 19)),  # Discover
    ((62, 62), (16, 17, 18, 19)),                # UnionPay
    ((50, 50), (16, 17, 18, 19)), ((56, 69), (16, 17, 18, 19)),  # Maestro
    ((9792, 9792), (16,)),                       # Troy
)


def _card_net_ok(d: str) -> bool:
    for (lo, hi), lens in _CARD_NETS:
        k = len(str(lo))
        if len(d) in lens and lo <= int(d[:k]) <= hi:
            return True
    return False


def _card_ok(s: str) -> bool:
    """Ödeme kartı: tek tip ayraç (hep boşluk, hep tire ya da hiç) ve ayraç varsa her grupta, bilinen bir kart ağının öneki ve uzunluğu,
    Luhn geçerli, tek haneden oluşmaz."""
    if " " in s and "-" in s:
        return False
    groups = re.split(r"[ -]", s)
    if len(groups) > 1 and not (len(groups) in (4, 5) and all(len(g) in (3, 4) for g in groups)):
        return False  # yarım gruplama (`68537664-5177-4955`, UUID başı) kart yazımı değildir
    d = _digits(s)
    if not 15 <= len(d) <= 19 or len(set(d)) == 1:
        return False
    return _card_net_ok(d) and _luhn_ok(d)


# Bağlam: ayraçsız yazılmış uzun sayının hemen önünde (aynı satırda, en çok 40 karakter) sipariş/takip/fatura/
# referans gibi bir kimlik sözcüğü varsa ve kart sözcüğü yoksa sayı kart değil o belgenin numarasıdır. Gruplu yazım
# (`4111 1111 1111 1111`) bağlamdan bağımsız yakalanır; kart sözcüğü her zaman kazanır.
_CARD_WORDS = re.compile(r"(?i)(?<![\w])(?:kart|kredi|banka|card|visa|master\s?card|amex|troy|cvv|cvc|son kullanma|expir)")
_ID_WORDS = re.compile(r"(?i)(?<![\w])(?:sipariş|siparis|takip|kargo|gönderi|gonderi|fatura|referans|ref|order|tracking|"
                       r"invoice|shipment|parcel|abone|müşteri|musteri|dosya|başvuru|basvuru|id)(?![\w])")


def _card_context_veto(text: str, m: "re.Match[str]") -> bool:
    if not m.group(0).isdigit():
        return False
    line_start = text.rfind("\n", 0, m.start()) + 1
    before = text[max(line_start, m.start() - 40):m.start()]
    return bool(_ID_WORDS.search(before)) and not _CARD_WORDS.search(before)


# Sayı adayı harf/rakamdan oluşan bir belirtecin parçası olamaz: özet (sha256 onaltılık), commit kimliği, base64
# içindeki rakam dizisi kimlik ya da kart değildir. Eskiden yalnız rakam sınırı vardı ve kaydın `source.hash`
# değerindeki rastlantısal dizi kart/TCKN sayılıp kayıt reddediliyordu (yaklaşık binde bir özet).
_NUM_START = r"(?<![\w.,/+])(?<!\w-)"
_NUM_END = r"(?![\w/+=])(?!-[^\W\d_])"


def _changes(s: str) -> float:
    """Karakter sınıfının (küçük, büyük, rakam) komşu karakterler arasında değişme oranı."""
    c = ["r" if ch.isdigit() else "b" if ch.isupper() else "k" for ch in s]
    return sum(a != b for a, b in zip(c, c[1:])) / max(1, len(s) - 1)


def _random_ok(s: str) -> bool:
    """Biçimsiz rastgele dizi: sınıflar sık değişir. Onaltılık (commit, özet) ve CamelCase ad elenir."""
    digits = sum(c.isdigit() for c in s)
    if not digits or re.fullmatch(r"[0-9a-f]+|[0-9A-F]+", s):
        return False
    if any(c.islower() for c in s) and any(c.isupper() for c in s):
        return _changes(s) >= 0.4
    return len(s) >= 28 and 3 <= digits < len(s) and _changes(s) >= 0.25


def _in_url(text: str, m: "re.Match[str]") -> bool:
    """Adresin içindeki dizi belge/video kimliğidir; adresteki sırlar kendi desenindedir."""
    start = max(text.rfind(ch, 0, m.start()) for ch in " \t\n\"'<>()") + 1
    return "://" in text[start:m.start()]


def _year_veto(text: str, m: "re.Match[str]") -> bool:
    """"pin kodu 2026'da değişti": birinci kişi olmayan biçimde yıl, kod değildir."""
    return not m.group("ben") and re.search(r"(?:19|20)\d\d$", m.group(0)) is not None


PATTERNS = (
    # Maskeleme anahtarın GÖVDESİNİ de kapsamalı: yalnız başlık maskelenirse base64 gövde metinde kalırdı. END
    # varsa blok sonuna dek; yoksa (kırpılmış çıktı) başlığı izleyen, tamamı base64 olan satırlar alınır.
    ("private_key", re.compile(r"-----BEGIN ([A-Z ]*)PRIVATE KEY( BLOCK|)-----(?:[\s\S]*?-----END \1PRIVATE KEY\2-----"
                               r"|(?:[ \t]*\r?\n[ \t]*[A-Za-z0-9+/=]{4,}(?=[ \t]*(?:\r?\n|$)))*)")),
    ("aws_access_key", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("github_token", re.compile(r"\b(ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{20,}\b")),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}\b")),
    # Yeni biçimli anahtarlar (sk-proj-/sk-svcacct-/sk-admin-) `-` ve `_` içerir; en az bir rakam şartı
    # kebab-case sözcük dizilerini eler. `sk-ant-` kendi desenindedir (çift rapor yok).
    ("openai_key", re.compile(r"\bsk-(?!ant-)(?:proj-|svcacct-|admin-)?(?=[A-Za-z0-9_-]*\d)[A-Za-z0-9_-]{32,}(?![A-Za-z0-9_-])")),
    ("slack_token", re.compile(r"\bxox[abpors]-[A-Za-z0-9-]{10,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("npm_token", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")),
    ("gitlab_token", re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}")),
    ("huggingface_token", re.compile(r"\bhf_[A-Za-z0-9]{34,}\b")),
    ("stripe_key", re.compile(r"\b[sr]k_live_[A-Za-z0-9]{24,}\b")),
    ("pypi_token", re.compile(r"\bpypi-AgEI[A-Za-z0-9_-]{50,}")),
    # Bot API anahtarı: `<bot no>:<35 karakter>`; adreste başına `bot` gelir (`/bot123…:AA…/getMe`).
    ("telegram_token", re.compile(r"(?<![A-Za-z0-9_-])(?:bot)?\d{8,10}:(?=[A-Za-z_-]*\d)[A-Za-z0-9_-]{35}(?![A-Za-z0-9_-])")),
    # İki `eyJ` bölümü (base64 JSON başlığı + yükü) yeterince belirgin; imza kısa da olabilir (S-101).
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{6,}(?![A-Za-z0-9_-])")),
    # `\b` yerine harf/rakam olmayan geriye bakış: `DB_PASSWORD=…`, `client_secret=…`, `GITHUB_TOKEN=…` (`_` sözcük
    # karakteridir, `\b` orada boşa çıkardı); anahtardan sonra tırnak (JSON `"password": "…"`) ve `_KEY` eki serbest.
    # Tırnaklı değer boşluk içerebilir ve kısa olabilir: `SECRET='two words'`, `SECRET="correct horse battery"` (S-101).
    ("password_assign", re.compile(r"(?i)(?<![A-Za-z0-9])(password|passwd|parola|şifre|sifre|api[_-]?key|secret(?:[_-]?key)?|token)[\"']?\s*[:=]\s*"
                                   r"(?![\"'][$<{*%])(?:\"[^\"\n$<{*%]{3,}\"|'[^'\n$<{*%]{3,}'|\S{6,})")),
    # Büyük harfli ortam değişkeni `…_KEY` adına uzun, rakamlı değer: `KEY_ENCRYPTION_KEY=9f86…`, `…_KEY: Qm9v…==`
    # (S-101). Yol (`SSH_KEY=~/.ssh/x`), yer tutucu (`${X}`, `<x>`) ve sözcük (`SORT_KEY=name`) geçer.
    ("env_key_assign", re.compile(r"(?<![A-Za-z0-9_])[A-Z][A-Z0-9_]*_KEY[\"']?\s*[:=]\s*[\"']?"
                                  r"(?=[A-Za-z0-9+/=_-]*\d)[A-Za-z0-9+/_-]{16,}=*(?![A-Za-z0-9+/_-])")),
    # HTTP kimlik başlığı: `Authorization: Bearer …`, `Bearer oba_…` (S-101). Değerde rakam şartı "Bearer authentication"
    # gibi düz yazıyı, karakter sınıfı `${TOKEN}`/`<token>` yer tutucularını eler.
    ("bearer_token", re.compile(r"(?i)\bBearer\s+(?=[A-Za-z0-9._~+/=-]*\d)[A-Za-z0-9._~+/-]{16,}=*")),
    # URL sorgusundaki OAuth kodu/belirteci: `callback?code=4/0Ae…`, `#access_token=…` (S-101).
    ("oauth_url_secret", re.compile(r"(?i)[?&#](?:code|access_token|id_token|refresh_token)=[A-Za-z0-9._~%/+-]{8,}")),
    # Çerez başlığında oturum/kimlik çerezi: `Cookie: better-auth.session_token=abc; theme=dark` (S-101).
    # Yalnız `Cookie:`/`Set-Cookie:` satırında; `theme=dark` gibi oturumsuz çerezler geçer.
    ("session_cookie", re.compile(r"(?i)\b(?:set-)?cookie\s*:[^\n]*?(?<![A-Za-z0-9])[\w.-]*(?:session|sess|sid|auth|token)[\w.-]*="
                                  r"(?![$<{*%;\s])[^;\s]{3,}")),
    # "secret <uzun hex>": değer sözcüğün hemen ardında, ayraçsız (`secret 9f86…a08 rejected`) (S-101).
    ("secret_hex", re.compile(r"(?i)(?<![\w])(?:secret|token|gizli anahtar)\s+[0-9a-f]{32,}(?![0-9a-z])")),
    # scheme://kullanıcı:parola@host — parola kısmı `$`, `<`, `{`, `*`, `%` ile başlıyorsa
    # yer tutucudur (${TOKEN}, <parola>, ***) ve geçer.
    ("url_credentials", re.compile(r"(?i)\b[a-z][a-z0-9+.-]{1,15}://[^\s/:@\"'<>]+:(?![$<{*%])[^\s/@\"'<>]+@[^\s/@\"'<>]+")),
    # Kişisel katman (0.77.0): kimlik, banka ve kart numaraları hafızaya girmez. Sezgisel (yalnız `tam` düzey: kayıt
    # yazımı, elle yazılan yüzey): sağlama toplamı tutan rastgele sayı kaynak kodda yanlış alarm olurdu. Kart deseni
    # 2-6 (ya da Troy 9792) ile başlar ve bilinen bir kart ağının önek ve uzunluğuna uymalıdır; 1 ile başlayan
    # milisaniye zaman damgaları (13 hane) adayı bile olmaz.
    ("tc_kimlik", _Checked(re.compile(_NUM_START + r"[1-9]\d{10}" + _NUM_END), _tckn_ok)),
    ("iban", _Checked(re.compile(r"(?<![A-Za-z0-9])[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,4})?(?![A-Za-z0-9])"),
                      _iban_ok)),
    ("card_number", _Checked(re.compile(_NUM_START + r"(?:[2-6]\d{3}|9792)(?:[ -]?\d{4}){2}[ -]?\d{3,4}(?:[ -]?\d{3})?"
                                        + _NUM_END),
                             _card_ok, _card_context_veto)),
    # "pin kodum 4821", "PIN: 4821", "doğrulama kodum 482913". Rakamdan sonra birim, ondalık ya da tarih gelirse geçer.
    ("pin_code", _Checked(re.compile(
        r"(?i)(?<!\w)(?:(?P<ben>pin\s+kod(?:um|umuz)|pin['\u2019]?im|my\s+pin(?:\s+code)?|şifrem|sifrem"
        r"|(?:onay|doğrulama|dogrulama|güvenlik|guvenlik|giriş|giris|sms)\s+kodum)"
        r"|pin(?:\s+(?:kod[ui]?|code))?)(?:\s+(?:is|şu|şöyle))?(?:\s*[:=]\s*|\s+)\d{4,8}(?![\w%]|[.,:/-]\d)"),
        lambda s: True, _year_veto)),
    # Önekli kimlikler (`ses_…`, `update-…`), yol ve paket özetleri geriye bakışla elenir.
    ("random_token", _Checked(re.compile(r"(?<![\w+/.%@#-])[A-Za-z0-9]{24,128}(?![\w+/-])"), _random_ok, _in_url)),
)

PRECISE = ("private_key", "aws_access_key", "github_token", "anthropic_key", "openai_key", "slack_token",
           "google_api_key", "jwt", "npm_token", "gitlab_token", "huggingface_token", "stripe_key", "pypi_token",
           "telegram_token")
LEVELS = ("tam", "kesin")

# "şifrem X", "parolası X", "şifreyi X olarak…", "password is X": ayraçsız (`:`/`=` olmadan) biçim.
# Yalnız BELİRLİ bir parolayı gösteren biçimler: iyelik (şifrem/şifresi/parolanız…), belirtme
# (şifreyi/parolayı) ve İngilizce tekil sözcük. Yalın "şifre"/"parola" ve çoğul ("şifreleri")
# alınmaz: "şifre politikası", "parolaları argon2id ile saklıyoruz" gibi genel cümlelerdir.
_PW_WORD = re.compile(
    r"(?i)(?<![\w])(?P<w>(?:şifre|sifre|parola)(?P<sfx>m|n|si|sı|miz|mız|niz|nız|y[iı])|password|passwd|passphrase|passcode)"
    r"(?![\w])(?:\s+(?:is|was|şu|şöyle)(?![\w]))?(?:\s*[:=]\s*|\s+)(?P<v>\S+)")
_QUOTES = "\"'`\u201c\u201d\u2018\u2019"
# Değerden sonra gelen "ile": araç/yöntem anlatılıyordur ("parolası bcrypt ile saklanır").
_MEANS_AFTER = re.compile(r"(?i)\s+ile(?![\w])")
# Parola değil teknik ad: "şifreyi SHA256 ile…", "parolası argon2id…".
_TECH = re.compile(r"(?i)^(sha-?\d*|md5|argon2\w*|bcrypt\w*|scrypt|pbkdf2\w*|aes-?\d*|rsa-?\d*|utf-?8|base64|hmac\w*|totp|2fa|mfa)$")
# Simge sınıfı bilerek dar: `-` `_` `/` `.` doğal metinde (e-posta, vault_kv, /etc/x, v1.2) bolca geçer.
_SYMBOLS = set("!@#$%^&*+=?~|<>{}[]()")


def _looks_like_password(raw: str, sfx: str) -> bool:
    """Ayraçsız biçimde değerin parolaya benzeyip benzemediği.

    Ölçüt (yanlış pozitifi düşük tutmak için doğal sözcüğü DIŞARIDA bırakır):
    - tırnak içinde ≥4 karakter ("şifrem 'güneş'") → açık değer bildirimi;
    - ≥6 karakter ve harf/rakam/simge sınıflarından en az ikisi ("hunter2abc", "Gizli!Kapı");
    - yalnız rakam ≥6 ise yalnız birinci kişi iyelikte ("şifrem 482913"); "şifresi 2024'te" geçer.
    Yalnız harften oluşan değer ("politikası", "sıfırlama", "değişti") hiçbir zaman eşleşmez.
    """
    quoted = raw[:1] in _QUOTES
    v = raw.strip(_QUOTES)
    v = re.sub("['\u2019][^\\W\\d_]+$", "", v)  # Türkçe ek: hunter2abc'dir → hunter2abc
    v = v.rstrip(".,;:!?)").strip(_QUOTES)
    if not v or _TECH.match(v):
        return False
    if quoted and any(q in raw[1:] for q in _QUOTES) and len(v) >= 4:
        return True
    if len(v) < 6:
        return False
    letters = any(c.isalpha() for c in v)
    digits = any(c.isdigit() for c in v)
    symbols = any(c in _SYMBOLS for c in v)
    if letters + digits + symbols >= 2:
        return True
    return digits and v.isdigit() and sfx.lower() in ("m", "miz", "mız")


def _password_phrase(text: str) -> bool:
    for m in _PW_WORD.finditer(text):
        if _MEANS_AFTER.match(text, m.end()):
            continue
        if _looks_like_password(m.group("v"), m.group("sfx") or ""):
            return True
    return False


def _redact_password_phrase(text: str, replacement: str) -> tuple[str, bool]:
    matched = False

    def _repl(m: re.Match) -> str:
        nonlocal matched
        if _MEANS_AFTER.match(text, m.end()):
            return m.group(0)
        if _looks_like_password(m.group("v"), m.group("sfx") or ""):
            matched = True
            return replacement
        return m.group(0)

    return _PW_WORD.sub(_repl, text), matched


def redact_with_hits(text: str, *, level: str = "tam", replacement: str = "[GIZLI]") -> tuple[str, list[str]]:
    """Metindeki gizli bilgi eşleşmelerini `replacement` ile değiştirir → (temiz metin, desen adları)."""
    if not text:
        return text, []
    if level not in LEVELS:
        raise ValueError(f"bilinmeyen kesinlik düzeyi: {level}")
    out = text
    hits: list[str] = []
    for name, rx in PATTERNS:
        if level == "kesin" and name not in PRECISE:
            continue
        if rx.search(out):
            hits.append(name)
            out = rx.sub(lambda _m: replacement, out)
    if level == "tam":
        out, pw_hit = _redact_password_phrase(out, replacement)
        if pw_hit:
            hits.append("password_phrase")
    return out, hits


def redact(text: str, *, level: str = "tam", replacement: str = "[GIZLI]") -> str:
    """Metindeki gizli bilgi eşleşmelerini `replacement` ile maskeler."""
    return redact_with_hits(text, level=level, replacement=replacement)[0]


def _hits(text: str, level: str = "tam") -> list[str]:
    if not text:
        return []
    if level not in LEVELS:
        raise ValueError(f"bilinmeyen kesinlik düzeyi: {level}")
    if level == "kesin":
        return [name for name, rx in PATTERNS if name in PRECISE and rx.search(text)]
    out = [name for name, rx in PATTERNS if rx.search(text)]
    if _password_phrase(text):
        out.append("password_phrase")
    return out


def scan(*texts: str, level: str = "tam") -> list[str]:
    """Verilen metinlerde bulunan desen adları (desen sırasıyla, tekrarsız)."""
    found: list[str] = []
    for t in texts:
        for name in _hits(t, level):
            if name not in found:
                found.append(name)
    order = [n for n, _ in PATTERNS] + ["password_phrase"]
    return sorted(found, key=order.index)


def _walk(value, path: str):
    """(alan yolu, dize) çiftleri: dict/list/tuple özyinelemeli. Dict anahtarı da taranır; yolunda
    anahtarın kendisi yerine `<anahtar>` yazılır (anahtar gizli bilgi olabilir)."""
    if isinstance(value, str):
        yield path, value
    elif isinstance(value, dict):
        for k, v in value.items():
            key = f"{path}.<anahtar>" if path else "<anahtar>"
            if isinstance(k, str):
                yield key, k
            # Gizli bilgi taşıyan anahtar alt alanların yoluna da yazılmaz.
            sub = key if isinstance(k, str) and _hits(k) else (f"{path}.{k}" if path else str(k))
            yield from _walk(v, sub)
    elif isinstance(value, (list, tuple)):
        for i, v in enumerate(value):
            yield from _walk(v, f"{path}[{i}]")


def scan_record(meta: dict, body: str = "") -> list[tuple[str, str]]:
    """Kaydın tamamını tarar → [(alan yolu, desen adı)]. Gizli değer sonuçta YOKTUR."""
    found: list[tuple[str, str]] = []
    for path, s in list(_walk(meta, "")) + [("body", body or "")]:
        for name in _hits(s):
            if (path, name) not in found:
                found.append((path, name))
    return found


def describe(found: list[tuple[str, str]]) -> str:
    """Ret iletisi için: `github_token (pattern), aws_access_key (tags[1])`."""
    return ", ".join(f"{name} ({path})" for path, name in found)
