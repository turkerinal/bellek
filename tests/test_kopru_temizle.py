"""S-165: genel (küresel) köprü kaldırıldı. Güncelleme/setup eski köprü dosyalarından YALNIZ bellek girdilerini
çıkarır; kullanıcının kendi ayarları ve kancaları kalır; doctor kalan girdiyi uyarır."""

import json
import os
import unittest
from unittest import mock

from bellek import doctor
from bellek.hosts import install
from .helpers import NOW, VaultCase

ESKI_CMD = '/usr/bin/python3 "/x/.bellek/motor/bin/bellek" hook --host claude --vault "/x"'


class KopruTemizle(VaultCase):
    def setUp(self):
        super().setUp()
        self.home = self.tmp / "ev"
        self.home.mkdir()
        self.yol = install.kopru_dosyalari(self.home)

    def yaz(self, host, data):
        p = self.yol[host]
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8", newline="")
        return p

    def test_claude_ayarindan_yalniz_bellek_kancasi_cikar(self):
        p = self.yaz("claude", {"model": "opus", "permissions": {"allow": ["Bash(ls:*)"]},
                                "hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": ESKI_CMD}]}],
                                          "Stop": [{"hooks": [{"type": "command", "command": "./benim.sh"}]}]}})
        self.assertEqual(install.kopru_temizle(self.home), [str(p)])
        d = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(d["model"], "opus")
        self.assertEqual(d["permissions"], {"allow": ["Bash(ls:*)"]})
        self.assertEqual(list(d["hooks"]), ["Stop"])
        self.assertEqual(install.kopru_temizle(self.home), [])  # ikinci çalıştırma: değişiklik yok

    def test_codex_yalniz_bizim_kancamizsa_dosya_silinir_yedek_kalir(self):
        p = self.yaz("codex", {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": ESKI_CMD}]}]}})
        install.kopru_temizle(self.home)
        self.assertFalse(p.exists())
        self.assertTrue(list(p.parent.glob("hooks.json.bak*")))

    def test_opencode_eklentisi_yalniz_bizimse_silinir(self):
        p = self.yaz("opencode", "// bellek OpenCode eklentisi — eski\n")
        install.kopru_temizle(self.home)
        self.assertFalse(p.exists())
        p = self.yaz("opencode", "// başkasının eklentisi\n")
        install.kopru_temizle(self.home)
        self.assertTrue(p.exists())

    def test_agy_bellek_girdisi_cikar_digeri_kalir(self):
        p = self.yaz("agy", {"bellek": {"Stop": []}, "mine": {"Stop": []}})
        install.kopru_temizle(self.home)
        self.assertEqual(list(json.loads(p.read_text(encoding="utf-8"))), ["mine"])

    def test_bozuk_json_dokunulmaz(self):
        p = self.yaz("claude", "{ kırık")
        self.assertEqual(install.kopru_temizle(self.home), [])
        self.assertEqual(p.read_text(encoding="utf-8"), "{ kırık")

    def test_tazeleme_eski_kopruyu_temizler_doctor_uyarir(self):
        self.yaz("agy", {"bellek": {"Stop": []}})
        with mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home), "BELLEK_KOPRU_TEMIZLE": "1"}):
            rep = doctor.check(self.root, NOW)
            self.assertTrue(any("eski genel köprü" in w for w in rep["warnings"]), rep["warnings"])
            install.refresh_hosts(self.root)
            rep = doctor.check(self.root, NOW)
        self.assertFalse(any("eski genel köprü" in w for w in rep["warnings"]), rep["warnings"])
        self.assertFalse(self.yol["agy"].exists())

    def test_install_global_bayragi_yok_sayilir(self):
        from bellek import cli
        kalan, kod = cli._kaldirilan(["install", "--host", "claude", "--global"])
        self.assertIsNone(kod)
        self.assertEqual(kalan, ["install", "--host", "claude"])


if __name__ == "__main__":
    unittest.main()
