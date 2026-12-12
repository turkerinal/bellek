"""Cihaz yedeğinin şifrelemesi (S-133): yalnız Python standart kitaplığı, dış program yok.

Neden: bellek Linux, Windows ve macOS'ta stdlib ile çalışır; şifreleme için ayrıca bir program (age, gpg,
openssl) kurdurmak her cihazda ek adım ve sürüm farkı demekti. Biçim her işletim sisteminde aynıdır.

Parçalar (hepsi bilinen yapı taşları; yalnız X25519 elle yazılı ve RFC 7748 test vektörleriyle sınanır):
- X25519 (RFC 7748) anahtar anlaşması: yedek almak YALNIZ açık anahtarı ister, hiçbir cihazda sır gerekmez.
- HKDF-SHA256 (RFC 5869): ortak sırdan şifreleme ve doğrulama anahtarı.
- SHAKE256 akışı ile XOR (anahtar her mesajda yeni geçici anahtardan türer, akış yeniden kullanılmaz).
- HMAC-SHA256: önce şifrele, sonra doğrula; bozulmuş ya da yanlış anahtarla açılan veri reddedilir.
- Parola: scrypt (n=2^17, r=8, p=1), Python'da yoksa PBKDF2-HMAC-SHA256 (600 000 tur); seçilen kasada yazılır.

Bu modül parola istemez, dosya yazmaz, ağa çıkmaz; yalnız bayt alır ve bayt verir.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import unicodedata

BICIM = b"BCY1"
ALICI_ONEK = "bcy1"
GIZLI_ONEK = "BELLEK-CY-GIZLI-1:"
ANAHTAR_BICIM = "bellek-cihaz-yedek-anahtar/1"
SCRYPT = {"ad": "scrypt", "n": 1 << 17, "r": 8, "p": 1}
PBKDF2 = {"ad": "pbkdf2-sha256", "tur": 600_000}
_P = 2 ** 255 - 19
_A24 = 121665
_TABAN = (9).to_bytes(32, "little")


class SifreHata(ValueError):
    """Açılamayan veri ya da yanlış parola (değer içermez)."""


# ---------------------------------------------------------------- X25519 (RFC 7748)


def x25519(k: bytes, u: bytes) -> bytes:
    if len(k) != 32 or len(u) != 32:
        raise ValueError("X25519 32 bayt ister")
    kb = bytearray(k)
    kb[0] &= 248
    kb[31] &= 127
    kb[31] |= 64
    n = int.from_bytes(kb, "little")
    x1 = (int.from_bytes(u, "little") & ((1 << 255) - 1)) % _P
    x2, z2, x3, z3, swap = 1, 0, x1, 1, 0
    for t in range(254, -1, -1):
        kt = (n >> t) & 1
        if swap ^ kt:
            x2, x3, z2, z3 = x3, x2, z3, z2
        swap = kt
        a = (x2 + z2) % _P
        aa = a * a % _P
        b = (x2 - z2) % _P
        bb = b * b % _P
        e = (aa - bb) % _P
        c = (x3 + z3) % _P
        d = (x3 - z3) % _P
        da = d * a % _P
        cb = c * b % _P
        x3 = (da + cb) * (da + cb) % _P
        z3 = x1 * (da - cb) * (da - cb) % _P
        x2 = aa * bb % _P
        z2 = e * (aa + _A24 * e) % _P
    if swap:
        x2, z2 = x3, z3
    return (x2 * pow(z2, _P - 2, _P) % _P).to_bytes(32, "little")


def anahtar_cifti() -> tuple[bytes, bytes]:
    """(gizli, açık), 32'şer bayt."""
    g = os.urandom(32)
    return g, x25519(g, _TABAN)


def acik_anahtar(gizli: bytes) -> bytes:
    return x25519(gizli, _TABAN)


# ---------------------------------------------------------------- yardımcılar


def hkdf(ikm: bytes, tuz: bytes, bilgi: bytes, n: int) -> bytes:
    prk = hmac.new(tuz, ikm, hashlib.sha256).digest()
    out, t, i = b"", b"", 1
    while len(out) < n:
        t = hmac.new(prk, t + bilgi + bytes([i]), hashlib.sha256).digest()
        out += t
        i += 1
    return out[:n]


def _akis_xor(veri: bytes, anahtar: bytes, etiket: bytes) -> bytes:
    if not veri:
        return b""
    akis = hashlib.shake_256(etiket + b"\x00" + anahtar).digest(len(veri))
    return (int.from_bytes(veri, "big") ^ int.from_bytes(akis, "big")).to_bytes(len(veri), "big")


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _b64c(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def alici_metni(acik: bytes) -> str:
    return ALICI_ONEK + _b64(acik)


def alici_coz(s: str) -> bytes | None:
    s = (s or "").strip()
    if not s.startswith(ALICI_ONEK) or len(s) != len(ALICI_ONEK) + 43:
        return None
    try:
        b = _b64c(s[len(ALICI_ONEK):])
    except (ValueError, TypeError):
        return None
    return b if len(b) == 32 else None


def gizli_metni(gizli: bytes) -> bytes:
    return (GIZLI_ONEK + _b64(gizli) + "\n").encode("ascii")


def gizli_coz(b: bytes) -> bytes:
    s = b.decode("ascii", "replace").strip()
    if not s.startswith(GIZLI_ONEK):
        raise SifreHata("gizli anahtar dosyası tanınmadı")
    try:
        g = _b64c(s[len(GIZLI_ONEK):])
    except (ValueError, TypeError):
        raise SifreHata("gizli anahtar dosyası bozuk") from None
    if len(g) != 32:
        raise SifreHata("gizli anahtar dosyası bozuk")
    return g


# ---------------------------------------------------------------- paket


def muhurle(veri: bytes, acik: bytes) -> bytes:
    """Açık anahtara şifreler: BCY1 ‖ geçici açık (32) ‖ etiket (32) ‖ şifreli veri."""
    e, epub = anahtar_cifti()
    ortak = x25519(e, acik)
    if not any(ortak):
        raise SifreHata("geçersiz açık anahtar")
    k = hkdf(ortak, epub + acik, b"bellek-cihaz-yedek/1 paket", 64)
    sifreli = _akis_xor(veri, k[:32], b"bellek-cy paket")
    etiket = hmac.new(k[32:], BICIM + epub + sifreli, hashlib.sha256).digest()
    return BICIM + epub + etiket + sifreli


def ac(veri: bytes, gizli: bytes) -> bytes:
    if len(veri) < 68 or veri[:4] != BICIM:
        raise SifreHata("paket biçimi tanınmadı")
    epub, etiket, sifreli = veri[4:36], veri[36:68], veri[68:]
    ortak = x25519(gizli, epub)
    if not any(ortak):
        raise SifreHata("paket bozuk")
    k = hkdf(ortak, epub + acik_anahtar(gizli), b"bellek-cihaz-yedek/1 paket", 64)
    if not hmac.compare_digest(etiket, hmac.new(k[32:], BICIM + epub + sifreli, hashlib.sha256).digest()):
        raise SifreHata("paket bu anahtarla açılmıyor ya da bozulmuş")
    return _akis_xor(sifreli, k[:32], b"bellek-cy paket")


# ---------------------------------------------------------------- parolalı gizli anahtar


def _kdf(parola: str, kdf: dict, tuz: bytes) -> bytes:
    p = unicodedata.normalize("NFC", parola).encode("utf-8")
    if kdf.get("ad") == "scrypt":
        if not hasattr(hashlib, "scrypt"):
            raise SifreHata("bu Python scrypt desteklemiyor; anahtar scrypt ile kilitli")
        n, r, pp = int(kdf["n"]), int(kdf["r"]), int(kdf["p"])
        return hashlib.scrypt(p, salt=tuz, n=n, r=r, p=pp, maxmem=256 * r * n + (1 << 20), dklen=64)
    if kdf.get("ad") == "pbkdf2-sha256":
        return hashlib.pbkdf2_hmac("sha256", p, tuz, int(kdf["tur"]), dklen=64)
    raise SifreHata("bilinmeyen parola türetme")


def _kdf_sec() -> dict:
    try:
        hashlib.scrypt(b"x", salt=b"y" * 16, n=SCRYPT["n"], r=SCRYPT["r"], p=SCRYPT["p"],
                       maxmem=256 * SCRYPT["r"] * SCRYPT["n"] + (1 << 20), dklen=16)
        return dict(SCRYPT)
    except (AttributeError, ValueError, MemoryError):
        return dict(PBKDF2)


def _baslik(d: dict) -> bytes:
    return json.dumps({k: d[k] for k in ("bicim", "kdf", "acik")}, sort_keys=True, ensure_ascii=True).encode()


def kilitle(gizli: bytes, parola: str, kdf: dict | None = None) -> str:
    """Gizli anahtarı parolayla kilitler; kasaya yazılacak JSON metni döner."""
    kdf = dict(kdf or _kdf_sec())
    kdf["tuz"] = _b64(os.urandom(16))
    d = {"bicim": ANAHTAR_BICIM, "kdf": kdf, "acik": alici_metni(acik_anahtar(gizli))}
    k = _kdf(parola, kdf, _b64c(kdf["tuz"]))
    d["sifreli"] = _b64(_akis_xor(gizli, k[:32], b"bellek-cy anahtar"))
    d["etiket"] = _b64(hmac.new(k[32:], _baslik(d) + _b64c(d["sifreli"]), hashlib.sha256).digest())
    return json.dumps(d, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def kilit_bilgi(metin: str) -> dict:
    try:
        d = json.loads(metin)
    except ValueError:
        raise SifreHata("anahtar dosyası bozuk") from None
    if not isinstance(d, dict) or d.get("bicim") != ANAHTAR_BICIM:
        raise SifreHata("anahtar dosyası tanınmadı")
    return d


def kilit_ac(metin: str, parola: str) -> bytes:
    d = kilit_bilgi(metin)
    try:
        k = _kdf(parola, d["kdf"], _b64c(d["kdf"]["tuz"]))
        sifreli, etiket = _b64c(d["sifreli"]), _b64c(d["etiket"])
    except (KeyError, TypeError, ValueError) as e:
        if isinstance(e, SifreHata):
            raise
        raise SifreHata("anahtar dosyası bozuk") from None
    if not hmac.compare_digest(etiket, hmac.new(k[32:], _baslik(d) + sifreli, hashlib.sha256).digest()):
        raise SifreHata("parola yanlış")
    gizli = _akis_xor(sifreli, k[:32], b"bellek-cy anahtar")
    if alici_metni(acik_anahtar(gizli)) != d["acik"]:
        raise SifreHata("anahtar dosyası bozuk")
    return gizli
