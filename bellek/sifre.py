"""Küçük sırların açık anahtarla mühürlenmesi (S-210): yalnız Python standart kitaplığı, dış program yok.

S-133'ün modülüdür; S-134 cihaz parçalarını şifresiz tutmaya karar verince kaldırılmıştı. Parolayla kilitleme bölümü geri
alınmadı: burada çözme anahtarı hiçbir depoda durmaz (`cihazaraci`: root'a ait dosya; `cihazparola`: kullanıcının kâğıdı).

- X25519 (RFC 7748) anahtar anlaşması: mühürlemek YALNIZ açık anahtarı ister.
- HKDF-SHA256 (RFC 5869): ortak sırdan şifreleme ve doğrulama anahtarı; `amac` iki kullanımı ayırır.
- SHAKE256 akışı ile XOR (her mühürde yeni geçici anahtar, akış yeniden kullanılmaz).
- HMAC-SHA256: önce şifrele, sonra doğrula; bozuk ya da yanlış anahtarla açılan veri reddedilir.

Yalnız X25519 elle yazılıdır ve sabit süreli DEĞİLDİR (Python tam sayıları). Bu metin root aracısının içine de aynen girer:
paket içi başka modül çağırmaz, dosya yazmaz, ağa çıkmaz."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os

BICIM = b"BMP1"
_P = 2 ** 255 - 19
_A24 = 121665
_TABAN = (9).to_bytes(32, "little")


class SifreHata(ValueError):
    """Açılamayan veri ya da geçersiz anahtar (değer içermez)."""


def x25519(k: bytes, u: bytes) -> bytes:
    if len(k) != 32 or len(u) != 32:
        raise SifreHata("X25519 32 bayt ister")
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


def acik_anahtar(gizli: bytes) -> bytes:
    return x25519(gizli, _TABAN)


def anahtar_cifti() -> tuple[bytes, bytes]:
    """(gizli, açık), 32'şer bayt."""
    g = os.urandom(32)
    return g, acik_anahtar(g)


def hkdf(ikm: bytes, tuz: bytes, bilgi: bytes, n: int) -> bytes:
    prk = hmac.new(tuz, ikm, hashlib.sha256).digest()
    out, t, i = b"", b"", 1
    while len(out) < n:
        t = hmac.new(prk, t + bilgi + bytes([i]), hashlib.sha256).digest()
        out += t
        i += 1
    return out[:n]


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def b64c(s: str) -> bytes:
    try:
        return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    except (ValueError, TypeError):
        raise SifreHata("mühür metni bozuk") from None


def parmak_izi(acik: bytes) -> str:
    h = hashlib.sha256(b"bellek-anahtar" + acik).hexdigest()[:16]
    return "-".join(h[i:i + 4] for i in range(0, 16, 4))


def _anahtarlar(ortak: bytes, epub: bytes, acik: bytes, amac: bytes) -> tuple[bytes, bytes]:
    if not any(ortak):
        raise SifreHata("geçersiz açık anahtar")
    k = hkdf(ortak, epub + acik, b"bellek-muhur/1 " + amac, 64)
    return k[:32], k[32:]


def _akis_xor(veri: bytes, anahtar: bytes) -> bytes:
    akis = hashlib.shake_256(b"bellek-muhur akis\x00" + anahtar).digest(len(veri))
    return bytes(a ^ b for a, b in zip(veri, akis))


def muhurle(veri: bytes, acik: bytes, amac: bytes) -> bytes:
    """Açık anahtara şifreler: BMP1 ‖ geçici açık (32) ‖ etiket (32) ‖ şifreli veri."""
    e, epub = anahtar_cifti()
    sk, dk = _anahtarlar(x25519(e, acik), epub, acik, amac)
    sifreli = _akis_xor(veri, sk)
    return BICIM + epub + hmac.new(dk, BICIM + epub + sifreli, hashlib.sha256).digest() + sifreli


def ac(muhur: bytes, gizli: bytes, amac: bytes) -> bytes:
    if len(muhur) < 68 or muhur[:4] != BICIM:
        raise SifreHata("mühür biçimi tanınmadı")
    epub, etiket, sifreli = muhur[4:36], muhur[36:68], muhur[68:]
    sk, dk = _anahtarlar(x25519(gizli, epub), epub, acik_anahtar(gizli), amac)
    if not hmac.compare_digest(etiket, hmac.new(dk, BICIM + epub + sifreli, hashlib.sha256).digest()):
        raise SifreHata("mühür bu anahtarla açılmıyor ya da bozulmuş")
    return _akis_xor(sifreli, sk)
