import shutil
import tempfile
import unittest
from pathlib import Path

from bellek import vault

NOW = "2026-11-12T12:00:00Z"


def src(ref="test:ref"):
    return {"type": "tool", "ref": ref}


# Temiz alt süreç ortamı: tests/__init__'in BELLEK_VEKTOR=0'ı os.environ'dan gelmez; burada açıkça kapatılır, yoksa
# geliştiricinin gerçek vektor.json'ı okunur ve her geçici vault için vektör sunucusu açılır.
# TMPDIR: alt sürecin geçici dosyaları koşu kökünde açılsın (tests/__init__ çıkışta siler); BELLEK_GUNCELLEME=0:
# ayrık güncelleme denetimi başlatılmasın.
CLEAN_ENV = {"PATH": "/usr/bin:/bin", "BELLEK_VEKTOR": "0", "BELLEK_GUNCELLEME": "0", "BELLEK_SISTEM": "0",
             "TMPDIR": tempfile.gettempdir()}


def draft(text, kind="fact", **kw):
    return vault.Draft(kind=kind, text=text, source=kw.pop("source", src()), **kw)


class VaultCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-test-"))
        self.root = vault.init_vault(self.tmp / "v")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def w(self, *drafts, now=NOW):
        return vault.write(self.root, list(drafts), now=now, turn_id="t")

    def notes(self):
        return sorted(p for p in (self.root / "notes").rglob("*.md"))
