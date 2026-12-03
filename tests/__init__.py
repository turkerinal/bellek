# Testler gerçek makinenin root durum dosyasına (/etc/bellek-yetki.json) bağlanmasın (hermetik): yetki.enabled()
# root durumunu önceler; geliştiricinin kurulu yetkisi testleri etkilemesin.
import atexit as _atexit
import os as _os
import shutil as _shutil
import tempfile as _tempfile

from bellek import yetki as _yetki

# Vektör araması (S-79) testlerde kapalı: geliştiricinin cihaz ayarı sonuçları değiştirmesin.
_os.environ["BELLEK_VEKTOR"] = "0"
# Kancalar testte ayrık `bellek guncelleme kontrol` süreci başlatmasın: ağa çıkıyor, test bitip geçici HOME silindikten
# sonra ~/.cache/bellek/guncelleme.json yazıp dizini /tmp'de yeniden yaratıyordu (2026-11-30 artık denetimi).
_os.environ["BELLEK_GUNCELLEME"] = "0"
# Kancalar testte ayrık `bellek sistem --tara` (gerçek nvidia-smi) süreci başlatmasın (S-111).
_os.environ["BELLEK_SISTEM"] = "0"

# Koşu başına tek geçici kök: tempfile'ın bütün dizinleri (ve TMPDIR'i miras alan alt süreçlerinkiler) bunun altında
# açılır, koşu bitince toptan silinir. Bir test kendi dizinini silmeyi unutsa ya da hata ile yarıda kalsa da /tmp'ye
# artık kalmaz (önceden her tam koşu /tmp'ye ~17 `tmp*` dizini bırakıyordu).
_KOSU_KOKU = _tempfile.mkdtemp(prefix="bellek-testkosu-")
_tempfile.tempdir = _KOSU_KOKU
_os.environ["TMPDIR"] = _KOSU_KOKU


def _kosu_kokunu_sil(path=_KOSU_KOKU):
    _shutil.rmtree(path, ignore_errors=True)


_atexit.register(_kosu_kokunu_sil)

_yetki.ROOT_STATE_PATH = _os.path.join(_tempfile.gettempdir(), "bellek-test-yok", "bellek-yetki.json")
