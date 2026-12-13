"""Çapraz platform dosya ve standart akış G/Ç yardımcıları (ağsız, bağımlılıksız).

Windows'ta:
- `os.open` O_BINARY olmadan dosyayı metin kipinde açar; `os.write` de LF'yi CRLF'ye çevirir. Notlar ve
  log bayt özetiyle doğrulandığı için her yazma bayrağına `O_BINARY` eklenir (POSIX'te 0, etkisiz). Metin kipli
  yazımlar `newline=""` ile açılır; `tests/test_platform_io.py` bunu statik olarak zorlar.
- Konsol ve boru kodlaması `cp1252`/`cp1254` olabilir; CLI ve kanca giriş noktaları standart akışları UTF-8'e
  çevirir (`utf8_stdio`).
- Salt okunur dosya silinemez (git nesneleri salt okunurdur): ağaç silme `rmtree` ile yapılır.
"""

import os
import sys

O_BINARY: int = getattr(os, "O_BINARY", 0)
_NT = os.name == "nt"


def _rm_readonly(func, path, exc) -> None:
    """rmtree hata işleyicisi. Windows: salt okunur bitini kaldırıp aynı işlemi bir kez yeniden dener. POSIX'te
    (ve yeniden deneme de olmazsa) özgün hata yükselir: `ignore_errors` kararını `rmtree` verir."""
    if _NT and isinstance(exc, PermissionError):
        import stat
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
            return
        except OSError:
            pass
    raise exc


# Windows: hedef dosyayı başka bir süreç (eşzamanlı kanca okuyucusu, virüs tarayıcısı, dizinleyici) paylaşım
# silme izni olmadan açık tutuyorsa `os.replace` PermissionError (WinError 5/32) verir; tutuş genelde
# milisaniyelerdir. Kısa aralıklarla yeniden denenir. POSIX'te doğrudan `os.replace` (davranış aynı).
_REPLACE_BEKLE = (0.01, 0.02, 0.05, 0.1, 0.2, 0.4)


def replace(src, dst) -> None:
    """`os.replace(src, dst)`; Windows'ta geçici paylaşım ihlalinde birkaç kez yeniden dener."""
    if not _NT:
        os.replace(src, dst)
        return
    import time
    for bekle in _REPLACE_BEKLE:
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            time.sleep(bekle)
    os.replace(src, dst)


def rmtree(path, ignore_errors: bool = False) -> None:
    """`shutil.rmtree` gibi; Windows'ta salt okunur dosyaları (git nesneleri) da siler."""
    import shutil

    def handler(func, p, exc):
        try:
            _rm_readonly(func, p, exc if isinstance(exc, BaseException) else exc[1])
        except OSError:
            if not ignore_errors:
                raise

    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=handler)
    else:
        shutil.rmtree(path, onerror=handler)


def utf8_stdio() -> None:
    """stdin/stdout/stderr destekliyorsa kodlamasını UTF-8'e çevirir (stdout/stderr için errors='replace')."""
    for stream, errors in ((sys.stdin, None), (sys.stdout, "replace"), (sys.stderr, "replace")):
        rec = getattr(stream, "reconfigure", None)
        if not callable(rec):
            continue
        kw = {"encoding": "utf-8"}
        if errors is not None:
            kw["errors"] = errors
        else:
            cur_err = getattr(stream, "errors", None)
            if cur_err:
                kw["errors"] = cur_err
        try:
            rec(**kw)
        except (OSError, ValueError):
            pass
