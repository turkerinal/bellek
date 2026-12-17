# Testler gerçek makinenin root durum dosyasına (/etc/bellek-yetki.json) bağlanmasın (hermetik): yetki.enabled()
# root durumunu önceler; geliştiricinin kurulu yetkisi testleri etkilemesin.
import atexit as _atexit
import os as _os
import tempfile as _tempfile

from bellek import yetki as _yetki

# Vektör araması (S-79) testlerde kapalı: geliştiricinin cihaz ayarı sonuçları değiştirmesin.
_os.environ["BELLEK_VEKTOR"] = "0"
# Kancalar testte ayrık `bellek guncelleme kontrol` süreci başlatmasın: ağa çıkıyor, test bitip geçici HOME silindikten
# sonra ~/.cache/bellek/guncelleme.json yazıp dizini /tmp'de yeniden yaratıyordu (2026-11-30 artık denetimi).
_os.environ["BELLEK_GUNCELLEME"] = "0"
# Kancalar testte ayrık `bellek sistem --tara` (gerçek nvidia-smi) süreci başlatmasın (S-111).
_os.environ["BELLEK_SISTEM"] = "0"
# S-156: geliştiricinin özet modeli seçimi (~/.config/bellek/ozet-model.json) testte gerçek agy/claude çağırmasın.
_os.environ["BELLEK_OZET_MODEL"] = "0"
# Windows/macOS: `gece kur` gerçek Görev Zamanlayıcısı/launchd kaydı yapmasın (araçlar mutlak yolla çağrılır, sahte
# PATH ikilisi yakalamaz). Zamanlayıcı dalları tests/test_zamanlayici.py'de taklitle sınanır.
_os.environ["BELLEK_GECE_ZAMANLAYICI"] = "0"
# S-122: `setup` global köprüyü varsayılan kurar; HOME'u yalıtmayan bir test gerçek ~/.claude vb. ayarlara yazmasın.
# Köprüyü sınayan testler yalıtılmış HOME ile bunu boşaltır ya da `--global` verir.
_os.environ["BELLEK_GLOBAL"] = "0"
# `night`/`update` ortak MCP/skill eşitlemesi gerçek ~/.claude.json, ~/.gemini ve opencode.json'a yazmasın;
# eşitleme tests/test_ortak.py'de yalıtılmış HOME ile sınanır.
_os.environ["BELLEK_ORTAK"] = "0"
# S-135: Claude Code bulut ortamında koşan testler kendiliğinden misafir cihaz (duet-web) sayılmasın.
_os.environ["BELLEK_BULUT"] = "0"
# Test koşusu bir `bellek devret` oturumu içinden başlatılmışsa devir ortam değişkenleri kanca testlerini
# bozmasın (hook.py devir oturumunda commit/otomatik oturum kaydı/güncelleme bildirimini atlar).
_os.environ.pop("BELLEK_DEVIR_DERINLIK", None)
_os.environ.pop("BELLEK_DEVIR_KAYNAK", None)
# Masaüstünde koşan testler geliştiricinin ekranında GERÇEK onay penceresi (kdialog/zenity) açmasın: "ajan reddedilir"
# testleri pencereye "Onayla" denince kırmızıya dönüyordu (2026-12-17, 11 test). Alt süreçler de bu ortamı miras alır;
# pencere yolunu sınayan testler DISPLAY'i kendileri taklit eder.
_os.environ.pop("DISPLAY", None)
_os.environ.pop("WAYLAND_DISPLAY", None)

# Koşu başına tek geçici kök: tempfile'ın bütün dizinleri (ve TMPDIR'i miras alan alt süreçlerinkiler) bunun altında
# açılır, koşu bitince toptan silinir. Bir test kendi dizinini silmeyi unutsa ya da hata ile yarıda kalsa da /tmp'ye
# artık kalmaz (önceden her tam koşu /tmp'ye ~17 `tmp*` dizini bırakıyordu).
_KOSU_KOKU = _tempfile.mkdtemp(prefix="bellek-testkosu-")
_tempfile.tempdir = _KOSU_KOKU
_os.environ["TMPDIR"] = _KOSU_KOKU


def _kosu_kokunu_sil(path=_KOSU_KOKU):
    from bellek import _io  # Windows: salt okunur git nesneleri de silinir (shutil.rmtree bırakıyordu)
    _io.rmtree(path, ignore_errors=True)


_atexit.register(_kosu_kokunu_sil)

_yetki.ROOT_STATE_PATH = _os.path.join(_tempfile.gettempdir(), "bellek-test-yok", "bellek-yetki.json")

# S-141: geliştiricinin kurulu uzak onayı testlerde gerçek Telegram isteği açmasın.
from bellek import uzakonay as _uzakonay

_uzakonay.AYAR_YOLU = _os.path.join(_tempfile.gettempdir(), "bellek-test-yok", "uzak-onay.json")

# Windows: SystemRoot vb. olmadan alt süreç kriptoyu/Winsock'u başlatamaz ("SSLError: unknown error", Win11'de
# ölçüldü). Testler POSIX anlamında hermetik ortam (yalnız PATH/HOME/XDG) kurar; burada YALNIZ işletim sisteminin
# zorunlu değişkenleri eksikse eklenir. PATH, ev dizini ve BELLEK_* dokunulmaz: hermetiklik korunur.
_WIN_OS_VARS = ("SystemRoot", "SystemDrive", "WINDIR", "COMSPEC", "PATHEXT")


def _with_os_vars(env, source):
    if env is None:
        return None
    have = {k.upper() for k in env}
    extra = {k: source[k] for k in _WIN_OS_VARS if k.upper() not in have and k in source}
    return {**env, **extra} if extra else env


def _utf8_text(kw):
    """Testin okuduğu alt süreç metni UTF-8'dir (ürün öyle yazar); Windows'ta `text=True` + kodlamasız okuma ANSI
    kod sayfasıyla (cp1252) çözer ve Türkçe çıktıyı bozar. Yalnız test sürecinin okumasını etkiler; ürün kodu
    `tests/test_platform_io.py` statik denetimiyle zaten `encoding=` vermek zorundadır."""
    if (kw.get("text") or kw.get("universal_newlines")) and kw.get("encoding") is None:
        kw = {**kw, "encoding": "utf-8"}
        kw.setdefault("errors", "replace")
    return kw


if _os.name == "nt":
    import subprocess as _subprocess

    _popen_init = _subprocess.Popen.__init__

    def _popen_init_os_vars(self, *a, **kw):
        if len(a) > 10:  # env konumsal (args, bufsize, executable, stdin, stdout, stderr, preexec_fn, close_fds,
            a = (*a[:10], _with_os_vars(a[10], _os.environ), *a[11:])  # shell, cwd, env)
        elif "env" in kw:
            kw["env"] = _with_os_vars(kw["env"], _os.environ)
        kw = _utf8_text(kw)
        _popen_init(self, *a, **kw)

    _subprocess.Popen.__init__ = _popen_init_os_vars
