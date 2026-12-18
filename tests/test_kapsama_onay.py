"""Onaylanan iş (S-61, S-165): bilinmeyen eylem reddedilir. Onay tek yoldan alınır (`cli._onay_al`)."""

import shutil
import tempfile
import unittest
from pathlib import Path

from bellek import onay


class Perform(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="bellek-onay-"))
        self.addCleanup(shutil.rmtree, self.root, True)

    def test_bilinmeyen_eylem(self):
        with self.assertRaises(onay.OnayError):
            onay.perform(self.root, "2026-11-12T12:00:00Z", {"eylem": "sil"})

    def test_uzaksiz_senkron_reddedilir(self):
        with self.assertRaises(onay.OnayError):
            onay.perform(self.root, "2026-11-12T12:00:00Z", {"eylem": "senkron"})


if __name__ == "__main__":
    unittest.main()
