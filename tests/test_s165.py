"""S-165 (0.107.0): esneklik ve verim. OpenCode kartı oturum başına bir kez; yazım kaynağı esnek."""

import json
import subprocess
import sys
import unittest

from bellek.hosts import hook

from .helpers import NOW, VaultCase, draft

BIN = __import__("pathlib").Path(__file__).resolve().parents[1] / "bin" / "bellek"


def run_hook(root, payload, host="claude", now=NOW):
    return hook.handle(host, root, payload, None, now)


class OpenCodeKartBirKez(VaultCase):
    def kart(self, sid, source="startup"):
        out = json.loads(run_hook(self.root, {"hook_event_name": "SessionStart", "session_id": sid, "source": source},
                                  host="opencode"))
        return out["hookSpecificOutput"]["bellekCard"]

    def test_ayni_oturum_ayni_karti_alir(self):
        self.w(draft("Kullanıcıya üstadım diye hitap edilir.", kind="preference"))
        ilk = self.kart("oc1")
        self.w(draft("Tercih edilen editör Helix.", kind="preference"))
        self.assertEqual(self.kart("oc1"), ilk, "eklenti yeniden başlayınca kart değişmemeli")
        self.assertIn("Helix", self.kart("oc2"), "yeni oturum güncel kartı alır")

    def test_claude_her_seferinde_kurar(self):
        self.w(draft("Kullanıcıya üstadım diye hitap edilir.", kind="preference"))
        run_hook(self.root, {"hook_event_name": "SessionStart", "session_id": "c1"})
        self.w(draft("Tercih edilen editör Helix.", kind="preference"))
        out = json.loads(run_hook(self.root, {"hook_event_name": "SessionStart", "session_id": "c1", "source": "compact"}))
        self.assertIn("Helix", out["hookSpecificOutput"]["additionalContext"])


class EsnekYazim(VaultCase):
    def cli(self, *a, code=0):
        r = subprocess.run([sys.executable, str(BIN), *a, "--vault", str(self.root)], capture_output=True, text=True,
                           timeout=60, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def test_kaynaksiz_ajan_yazimi_oturum_kaynagiyla_gecer(self):
        r = self.cli("write", "--kind", "fact", "--text", "Sunucu portu 2222.", "--session", "abc123", "--json")
        nid = json.loads(r.stdout)[0]["path"]
        meta = (self.root / nid).read_text(encoding="utf-8")
        self.assertIn('"ref": "session:abc123"', meta)
        self.assertIn('"type": "tool"', meta)

    def test_olmayan_dosya_kaynagi_arac_kaynagina_duser(self):
        r = self.cli("write", "--kind", "fact", "--text", "Port 2222 açık.", "--source-type", "file", "--ref", "yok.md",
                     "--quote", "Port 2222")
        self.assertIn("source.missing", r.stderr)
        self.assertIn("written", r.stdout)

    def test_alinti_dosyada_yoksa_arac_kaynagina_duser(self):
        (self.root / "belge.md").write_text("başka bir metin\n", encoding="utf-8", newline="")
        r = self.cli("write", "--kind", "fact", "--text", "Port 2222 açık.", "--source-type", "file", "--ref", "belge.md",
                     "--quote", "Port 2222 açık")
        self.assertIn("source.quote_not_found", r.stderr)

    def test_bos_ref_hala_reddedilir(self):
        self.cli("write", "--kind", "fact", "--text", "x y z", "--source-type", "tool", "--ref", "", code=3)



class UzakOnayTestYalitimi(unittest.TestCase):
    def test_ortam_degiskeni_uzak_onayi_kapatir(self):
        import os
        from unittest import mock
        from bellek import uzakonay
        with mock.patch.object(uzakonay, "ayar", return_value={"sohbetler": [1]}), \
                mock.patch.dict(os.environ, {"BELLEK_UZAK_ONAY": "0"}):
            self.assertFalse(uzakonay.etkin())
        with mock.patch.object(uzakonay, "ayar", return_value={"sohbetler": [1]}), \
                mock.patch.dict(os.environ, {"BELLEK_UZAK_ONAY": "1"}):
            self.assertEqual(uzakonay.etkin(), uzakonay.destekleniyor())


if __name__ == "__main__":
    unittest.main()
