"""Yerel ingest/recall sunucusu: `bellek serve [--port 8765]`.

Yalnız 127.0.0.1'e bağlanır (adres seçeneği yoktur); her istek `Authorization: Bearer <token>` ister
(token `.bellek/serve-token`, 0600, ilk çalıştırmada atomik üretilir). Uçlar:

  POST /write   {"kind","text","source":{type,ref,quote?},"scope"?,"body"?,"tags"?,...} → WriteResult
  GET  /recall?q=...&scope=...&mode=explicit|strict → RecallResult
  GET  /health → {"ok": true}

Yazma aynı `vault.write_retry()` üzerinden gider (tek yazar, aynı doğrulama, aynı kapılar).
`authored_by=user` sunucudan KABUL EDİLMEZ (insan doğrulaması yok; serve ajan/araç kanalıdır).

Sınırlar: gövde ≤ 256 KB ve yalnız sayısal `Content-Length` ile (chunked yok); her alanın tipi tek bir
doğrulayıcıdan geçer (hatalı alanların hepsi 400 yanıtında listelenir); Host başlığı loopback adı
olmalı (DNS rebinding), tarayıcı `Origin`'i yalnız loopback ya da tarayıcı eklentisi olabilir; aynı anda
en çok MAX_CONCURRENT istek; okuma zaman aşımı. Beklenmeyen hata 500 JSON'dur, iz dökümü istemciye gitmez.
"""

from __future__ import annotations

import hmac
import json
import os
import re
import secrets
import stat
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .. import _io
from .. import audit, recall, schema, vault
from ..locking import LockBusy

MAX_BODY = 256 * 1024
MAX_CONCURRENT = 16
READ_TIMEOUT = 15  # sn: gövdesini göndermeyen istemci iş parçacığını süresiz tutmasın
TOKEN_RE = re.compile(r"[\x21-\x7e]{32,512}")  # boşluksuz yazdırılabilir ASCII, en az 32 karakter
LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
EXTENSION_SCHEMES = frozenset({"chrome-extension", "moz-extension", "safari-web-extension"})

# Alan şeması: ad → (tip, zorunlu). "strs" = dize listesi. Bilinmeyen alan reddedilir
# (`authored_by` ve `_user_verified` gibi iç alanlar bu yüzden sunucudan verilemez).
STR, STRS, OBJ = "str", "strs", "obj"
FIELDS = {"kind": (STR, True), "text": (STR, True), "source": (OBJ, True), "scope": (STR, False),
          "body": (STR, False), "entity": (STR, False), "attribute": (STR, False), "agent": (STR, False),
          "supersedes": (STRS, False), "tags": (STRS, False), "state": (STR, False), "due": (STR, False),
          "pattern": (STR, False), "why_wrong": (STR, False), "applies_to": (STRS, False),
          "visibility": (STR, False), "evidence": (STRS, False), "owner": (STR, False), "topic": (STR, False)}
SOURCE_FIELDS = {"type": (STR, True), "ref": (STR, True), "quote": (STR, False)}
EXTRA = ("state", "due", "pattern", "why_wrong", "applies_to", "visibility", "evidence", "owner", "tags", "topic")


class TokenError(RuntimeError):
    pass


def token_path(root: Path) -> Path:
    return Path(root) / ".bellek" / "serve-token"


def _read_token(p: Path) -> str | None:
    """None: dosya yok. "": boş/yalnız boşluk (yarıda kalmış eski üretim) → yeniden üretilir.
    Gevşek izin, sembolik bağ, başkasının dosyası ya da zayıf belirteç REDDEDİLİR (sessizce düzeltilmez:
    belirteç zaten sızmış olabilir; yenisini kullanıcı bilerek üretir)."""
    try:
        st = os.lstat(p)
    except FileNotFoundError:
        return None
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise TokenError(f"{p.name} düzenli dosya değil (sembolik bağ?); sil, yeniden üretilir")
    try:
        tok = p.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as e:
        raise TokenError(f"{p.name} okunamadı ({type(e).__name__}); sil, yeniden üretilir") from None
    if not tok:
        return ""
    if os.name != "nt":
        if st.st_mode & 0o077:
            raise TokenError(f"{p.name} izinleri gevşek ({oct(st.st_mode & 0o777)}); belirteç başkalarınca "
                             "okunmuş olabilir: dosyayı sil (yenisi 0600 üretilir) ya da `chmod 600` ver")
        if hasattr(os, "getuid") and st.st_uid != os.getuid():
            raise TokenError(f"{p.name} başka bir kullanıcıya ait; sil, yeniden üretilir")
    if not TOKEN_RE.fullmatch(tok):
        raise TokenError(f"{p.name} geçersiz ya da zayıf (en az 32 boşluksuz ASCII karakter); sil, yeniden üretilir")
    return tok


def _write_token(p: Path, replace: bool) -> None:
    """Geçici dosyaya 0600 yaz, fsync, sonra tek adımda yerine koy: yarıda kalan üretim hedefte boş
    dosya bırakamaz. İlk üretimde hard link (var olanın üstüne yazmaz: eşzamanlı iki başlatmada ikisi de
    aynı belirteci okur); link desteklenmiyorsa os.replace."""
    tmp = p.with_name(f".{p.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | _io.O_BINARY, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            f.write(secrets.token_urlsafe(32) + "\n")
            f.flush()
            os.fsync(f.fileno())
        if replace:
            os.replace(tmp, p)
            return
        try:
            os.link(tmp, p)
        except FileExistsError:
            return  # yarışı başka süreç kazandı; onun belirteci okunur
        except OSError:
            os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)


def ensure_token(root: Path) -> str:
    p = token_path(root)
    p.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(3):
        cur = _read_token(p)
        if cur:
            return cur
        _write_token(p, replace=cur == "")
    raise TokenError(f"{p.name} üretilemedi")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _type_ok(v, t: str) -> bool:
    if t == STR:
        return isinstance(v, str)
    if t == OBJ:
        return isinstance(v, dict)
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


_TYPE_NAMES = {STR: "metin", STRS: "metin listesi", OBJ: "nesne"}


def check_fields(obj: dict, spec: dict, prefix: str = "") -> list[str]:
    """Bütün hataları birlikte döndürür (ilkinde durmaz): bilinmeyen, eksik, yanlış tipli alanlar.
    `null` isteğe bağlı alanda yok sayılır; zorunlu alanda eksiktir."""
    errs = [f"{prefix}{k}: bilinmeyen alan" for k in sorted(set(obj) - set(spec), key=str)]
    for k, (t, required) in spec.items():
        v = obj.get(k)
        if v is None:
            if required:
                errs.append(f"{prefix}{k}: eksik")
        elif not _type_ok(v, t):
            errs.append(f"{prefix}{k}: {_TYPE_NAMES[t]} olmalı")
    return errs


def validate_write(d) -> list[str]:
    if not isinstance(d, dict):
        return ["gövde: JSON nesnesi olmalı"]
    errs = check_fields(d, FIELDS)
    if isinstance(d.get("source"), dict):
        errs += check_fields(d["source"], SOURCE_FIELDS, "source.")
    return errs


def _host_name(v: str) -> str:
    v = v.strip().lower()
    if v.startswith("["):
        return v[1:v.find("]")] if "]" in v else ""
    return v.rsplit(":", 1)[0] if v.count(":") == 1 else v


def origin_ok(origin: str | None) -> bool:
    """Origin yoksa (curl, betik) geçer; tarayıcıdan yalnız loopback sayfası ya da eklenti."""
    if origin is None:
        return True
    try:
        u = urlparse(origin.strip())
        host = u.hostname or ""
    except ValueError:  # `http://[::1` gibi bozuk Origin: 500 değil RET
        return False
    if u.scheme in EXTENSION_SCHEMES:
        return True
    return u.scheme in ("http", "https") and host in LOOPBACK


_THROTTLE: dict[str, float] = {}
THROTTLE_SECONDS = 10.0


def _count_throttled(root: Path, reason: str) -> None:
    """Kimliksiz/yasak istekler sayaç günlüğünü sınırsız büyütmesin (S-74): neden başına süreç içinde
    THROTTLE_SECONDS'te en çok bir satır."""
    import time
    t = time.monotonic()
    if t - _THROTTLE.get(reason, -1e9) < THROTTLE_SECONDS:
        return
    _THROTTLE[reason] = t
    audit.count(root, _now(), "gate_blocked", reason=reason)


def make_handler(root: Path, token: str):
    if not isinstance(token, str) or not TOKEN_RE.fullmatch(token):
        raise TokenError("serve belirteci boş ya da zayıf; sunucu başlatılmaz")
    want = token.encode("utf-8")
    slots = threading.BoundedSemaphore(MAX_CONCURRENT)

    class H(BaseHTTPRequestHandler):
        server_version = "bellek"
        sys_version = ""  # Python sürümü başlıkta ilan edilmez
        timeout = READ_TIMEOUT

        def log_message(self, fmt, *args):  # erişim günlüğü stdout'a değil, sessizce geçilir
            return

        def _send(self, code: int, obj) -> None:
            self._sent = True
            if code >= 400:
                self.close_connection = True  # okunmamış gövde sonraki istek diye ayrıştırılmasın
            data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def _guarded(self, fn) -> None:
            """Her istek: eşzamanlılık sınırı, Host/Origin denetimi, sonra işleyici. Hiçbir girdi işleyiciyi
            yanıtsız düşürmez: beklenmeyen hata sayaçla iz bırakır, istemciye yalnız 500 + genel ileti gider."""
            self._sent = False
            if not slots.acquire(blocking=False):
                self.close_connection = True
                return self._send(503, {"error": "meşgul"})
            try:
                if _host_name(self.headers.get("Host") or "") not in LOOPBACK:
                    _count_throttled(root, "serve_host")
                    return self._send(421, {"error": "Host loopback değil"})
                if not origin_ok(self.headers.get("Origin")):
                    _count_throttled(root, "serve_origin")
                    return self._send(403, {"error": "Origin izinli değil"})
                fn()
            except TimeoutError:
                self.close_connection = True
                if not self._sent:
                    self._send_quiet(408, {"error": "zaman aşımı"})
            except Exception as e:  # noqa: BLE001 — iç hata istemciye sızdırılmaz
                self.close_connection = True
                try:
                    audit.count(root, _now(), "failopen_total", where="serve", error=type(e).__name__)
                except Exception:  # noqa: BLE001
                    pass
                if not self._sent:
                    self._send_quiet(500, {"error": "iç hata"})
            finally:
                slots.release()

        def _send_quiet(self, code: int, obj) -> None:
            try:
                self._send(code, obj)
            except OSError:
                pass

        def _auth(self) -> bool:
            scheme, _, cred = (self.headers.get("Authorization") or "").partition(" ")
            cred = cred.strip().encode("utf-8", "surrogateescape")
            # Boş belirteç hiçbir koşulda geçmez; karşılaştırma sabit zamanlı (bayt üzerinde: ASCII
            # olmayan başlık compare_digest'i düşürmez).
            ok = scheme.lower() == "bearer" and bool(cred) and hmac.compare_digest(cred, want)
            if not ok:
                _count_throttled(root, "serve_auth")
                self._send(401, {"error": "yetkisiz"})
            return ok

        def do_GET(self):
            self._guarded(self._get)

        def do_POST(self):
            self._guarded(self._post)

        def _get(self):
            u = urlparse(self.path)
            if u.path == "/health":
                return self._send(200, {"ok": True})
            if not self._auth():
                return
            if u.path != "/recall":
                return self._send(404, {"error": "yok"})
            q = parse_qs(u.query)
            query = (q.get("q") or [""])[0]
            mode = (q.get("mode") or ["explicit"])[0]
            scope = (q.get("scope") or ["global"])[0]
            if mode not in ("explicit", "strict"):
                return self._send(400, {"error": "mode: explicit|strict"})
            if not schema.SCOPE_RE.fullmatch(scope):
                return self._send(400, {"error": "scope geçersiz"})
            res = recall.search(root, query, scope=scope, now=_now(), mode=mode)
            return self._send(200, res.as_dict())

        def _body_length(self) -> int | None:
            """Geçerli uzunluk ya da None (yanıt gönderildi)."""
            if self.headers.get("Transfer-Encoding"):
                self.close_connection = True
                self._send(411, {"error": "Transfer-Encoding desteklenmez; Content-Length ver"})
                return None
            vals = self.headers.get_all("Content-Length") or []
            if not vals:
                self._send(411, {"error": "Content-Length gerekli"})
                return None
            if len(set(v.strip() for v in vals)) != 1 or not re.fullmatch(r"[0-9]{1,9}", vals[0].strip()):
                self.close_connection = True
                self._send(400, {"error": "Content-Length geçersiz"})
                return None
            n = int(vals[0].strip())
            if n == 0 or n > MAX_BODY:
                self.close_connection = True
                self._send(413, {"error": f"gövde boyutu 1..{MAX_BODY} bayt olmalı"})
                return None
            return n

        def _post(self):
            if not self._auth():
                return
            if urlparse(self.path).path != "/write":
                return self._send(404, {"error": "yok"})
            n = self._body_length()
            if n is None:
                return
            raw = self.rfile.read(n)
            if len(raw) != n:
                self.close_connection = True
                return self._send(400, {"error": "gövde Content-Length'ten kısa"})
            try:
                d = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError, RecursionError):
                return self._send(400, {"error": "JSON değil"})
            errs = validate_write(d)
            if errs:
                return self._send(400, {"error": "geçersiz alanlar", "fields": errs})
            extra = {k: d[k] for k in EXTRA if d.get(k) is not None}
            dr = vault.Draft(kind=d["kind"], text=d["text"], source=dict(d["source"]),
                             scope=d.get("scope") or "global", body=d.get("body") or "",
                             agent=d.get("agent"), entity=d.get("entity"), attribute=d.get("attribute"),
                             supersedes=list(d.get("supersedes") or []), authored_by="agent", extra=extra)
            try:
                (r,) = vault.write_retry(root, [dr], now=_now(), turn_id=f"serve-{_now()}", session="serve")
            except LockBusy:
                return self._send(503, {"error": "kilit meşgul", "exit": 75})
            return self._send(200 if r.status != "rejected" else 422, r.__dict__)

    return H


def serve(root: Path, port: int = 8765, ready=None) -> None:
    root = Path(root).resolve()
    tok = ensure_token(root)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(root, tok))
    httpd.daemon_threads = True
    if ready:
        ready(httpd)
    try:
        httpd.serve_forever()
    finally:
        httpd.server_close()
