"""S-125: private olduğu doğrulanmış vault'ta kişisel bilgi (ev yolu, e-posta) taraması atlanır; sır taraması
her durumda yapılır. Karar çevrimdışıdır (son doğrulama kaydı) ve fail-closed: uzak yok, eşleşmeyen uzak,
public ya da bayat doğrulama → tam tarama."""

import json
import unittest

from bellek import doctor, gizlilik, senkron, vcs

from .helpers import NOW
from .test_gizlilik import GH, GitCase
from .test_vcs import git

URL = "https://github.com/ornek/bellek-vault.git"
SLUG = "ornek/bellek-vault"


@unittest.skipUnless(vcs.available(), "git kurulu değil")
class PrivateVault(GitCase):
    def setUp(self):
        super().setUp()
        self.put("notlar/a.md", "yol: /home/baska/proje ve posta: kisi@example.com\n")
        self.commit_all("kişisel bilgi")

    def verified(self, private=True, slug=SLUG, ts=NOW):
        st = senkron.load_state(self.root)
        st["gizlilik"] = {"slug": slug, "private": private, "ts": ts}
        senkron.save_state(self.root, st)

    def remote(self, url=URL, name="origin"):
        git(self.root, "remote", "add", name, url)

    def test_private_verified_skips_personal(self):
        self.remote()
        self.verified()
        self.assertEqual(senkron.private_dogrulama(self.root, NOW)["slug"], SLUG)
        gz = doctor.check(self.root, NOW)["info"]["gizlilik"]
        self.assertTrue(gz["kisisel_atlandi"])
        self.assertEqual((gz["abs_paths"], gz["emails"]), (0, 0))
        self.assertIn("private depo", gz["kisisel_not"])

    def test_secret_scan_still_runs_on_private(self):
        self.remote()
        self.verified()
        self.put("sizinti.txt", f"anahtar: {GH}\n")
        self.commit_all("sızıntı")
        rep = doctor.check(self.root, NOW)
        self.assertTrue(rep["info"]["gizlilik"]["secrets"])
        self.assertTrue(any("sır deseni" in w for w in rep["warnings"]))
        out = self.cli("gizlilik", code=1)
        self.assertTrue(out["secrets"])

    def test_fail_closed_cases(self):
        # uzak yok
        self.verified()
        self.assertIsNone(senkron.private_dogrulama(self.root, NOW))
        # public
        self.remote()
        self.verified(private=False)
        self.assertIsNone(senkron.private_dogrulama(self.root, NOW))
        # bayat doğrulama (azami gün aşıldı)
        self.verified(ts="2026-10-01T00:00:00Z")
        self.assertIsNone(senkron.private_dogrulama(self.root, NOW))
        # başka depoya giden ikinci uzak / push adresi
        self.verified()
        self.assertIsNotNone(senkron.private_dogrulama(self.root, NOW))
        git(self.root, "remote", "set-url", "--add", "--push", "origin", "https://github.com/ornek/acik-depo.git")
        self.assertIsNone(senkron.private_dogrulama(self.root, NOW))

    def test_unverified_scans_personal(self):
        self.remote()
        gz = doctor.check(self.root, NOW)["info"]["gizlilik"]
        self.assertFalse(gz["kisisel_atlandi"])
        self.assertGreater(gz["abs_paths"], 0)
        self.assertGreater(gz["emails"], 0)

    def test_cli_reports_skip(self):
        from datetime import datetime, timezone
        self.remote()
        self.verified(ts=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))  # alt süreç gerçek saati kullanır
        out = self.cli("gizlilik")
        self.assertTrue(out["kisisel_atlandi"])
        self.assertIn(SLUG, out["kisisel_not"])

    def test_path_repo_always_full_scan(self):
        """--path ile verilen depo (yayına gidebilir) vault'un private kararından etkilenmez."""
        self.remote()
        self.verified()
        out = self.cli("gizlilik", "--path", str(self.root))
        self.assertFalse(out["kisisel_atlandi"])
        self.assertGreater(out["abs_paths"], 0)

    def test_push_check_default_unchanged(self):
        rep = gizlilik.push_check(self.root)
        self.assertFalse(rep["kisisel_atlandi"])
        self.assertGreater(rep["abs_paths"], 0)
        self.assertEqual(json.loads(json.dumps(rep))["emails"], rep["emails"])
