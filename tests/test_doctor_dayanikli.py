"""doctor bozuk indekste ve hedefi silinmiş simgesel bağda çökmez: sorunu bildirir, öteki denetimleri bitirir.
`--fix-safe` indeksi notlardan yeniden kurar; notlara, bağlara, kilitli ya da izinsiz indekse dokunmaz."""

import contextlib
import hashlib
import io
import os
import sqlite3
import unittest
from unittest import mock

from bellek import doctor, index

from .helpers import NOW, VaultCase, draft


def _notlar(root) -> dict:
    return {p.relative_to(root).as_posix(): (os.readlink(p) if p.is_symlink() else hashlib.sha256(p.read_bytes()).hexdigest())
            for p in (root / "notes").rglob("*") if p.is_symlink() or p.is_file()}


class _Taban(VaultCase):
    def setUp(self):
        super().setUp()
        self.w(*[draft(f"kira sözleşmesi {i} numaralı dosyada duruyor") for i in range(40)])
        doctor.check(self.root, NOW)
        self.db = index.db_path(self.root)
        with contextlib.closing(sqlite3.connect(self.db)) as c:
            c.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def bak(self, **kw):
        with contextlib.redirect_stderr(io.StringIO()):
            return doctor.check(self.root, NOW, **kw)

    def artik(self):
        return sorted(p.name for p in self.db.parent.iterdir() if "onarim" in p.name)


class BozukIndeks(_Taban):
    def bozuk_haller(self):
        ham = self.db.read_bytes()
        yield "çöp", b"cop icerik " * 4000
        for boy in (50, 1000, 5000, len(ham) // 2, len(ham) - 5000):
            yield f"kesik {boy}", ham[:boy]
        yield "ortası çöp", ham[:4096] + b"\xff" * (len(ham) - 4096)

    def test_bildirir_ve_oteki_denetimler_biter(self):
        temiz = self.bak()
        for ad, veri in list(self.bozuk_haller()):
            with self.subTest(ad):
                self.db.write_bytes(veri)
                rep = self.bak()
                hata = [e for e in rep["errors"] if "indeksi bozuk" in e]
                self.assertEqual(len(hata), 1, rep["errors"])
                self.assertIn("doctor --fix-safe", hata[0])
                self.assertFalse(rep["ok"])
                self.assertEqual(rep["info"]["notes"], 40)
                self.assertEqual(self.db.read_bytes(), veri)  # bayraksız koşu onarmaz
                eksik = set(temiz["info"]) - set(rep["info"])
                self.assertFalse({"schema", "tampered"} & eksik)
                self.assertEqual([w for w in temiz["warnings"] if w not in rep["warnings"]], [])

    def test_fix_safe_yeniden_kurar(self):
        temiz, once = self.bak(), _notlar(self.root)
        for ad, veri in list(self.bozuk_haller()):
            with self.subTest(ad):
                self.db.write_bytes(veri)
                rep = self.bak(fix_safe=True)
                self.assertEqual(rep["errors"], [])
                self.assertEqual([w for w in rep["warnings"] if "yeniden kuruldu" in w][1:], [])
                self.assertTrue(any("yeniden kuruldu" in w for w in rep["warnings"]))
                self.assertEqual(rep["info"]["active"], temiz["info"]["active"])
                self.assertEqual(self.artik(), [])
                self.assertEqual(self.bak()["warnings"], temiz["warnings"])
        self.assertEqual(_notlar(self.root), once)

    def test_kurulamazsa_eldeki_dosya_kalir(self):
        veri = b"cop icerik " * 4000
        self.db.write_bytes(veri)
        with mock.patch.object(index, "index_note", side_effect=OSError("disk dolu")):
            rep = self.bak(fix_safe=True)
        self.assertTrue(any("yeniden kurulamadı" in e and "disk dolu" in e for e in rep["errors"]), rep["errors"])
        self.assertEqual(self.db.read_bytes(), veri)
        self.assertEqual(self.artik(), [])

    def test_saglam_indeks_onarilmaz(self):
        with mock.patch.object(index, "_rebuild") as r:
            self.assertIsNone(index.onar(self.root, NOW))
        r.assert_not_called()

    def test_denetim_sirasinda_cikan_bozukluk_yarim_rapor_birakmaz(self):
        asil, n = doctor._zincirler, []

        def bir_kez(report, conn):
            if not n:
                n.append(1)
                report["warnings"].append("yarım")
                self.db.write_bytes(b"cop" * 9000)
                raise sqlite3.DatabaseError("database disk image is malformed")
            return asil(report, conn)
        with mock.patch.object(doctor, "_zincirler", bir_kez):
            rep = self.bak(fix_safe=True)
        self.assertNotIn("yarım", rep["warnings"])
        self.assertEqual(rep["errors"], [])

    def test_kilit_ve_izin_bozukluk_sayilmaz(self):
        veri = self.db.read_bytes()
        for ileti in ("database is locked", "unable to open database file", "attempt to write a readonly database"):
            with self.subTest(ileti), mock.patch.object(index, "catch_up", side_effect=sqlite3.OperationalError(ileti)), \
                    mock.patch.object(index, "onar") as onar:
                with self.assertRaises(sqlite3.OperationalError):
                    self.bak(fix_safe=True)
                onar.assert_not_called()
        self.assertEqual(self.db.read_bytes(), veri)

    @unittest.skipIf(os.name == "nt" or (hasattr(os, "geteuid") and os.geteuid() == 0), "izin sınanamaz")
    def test_izinsiz_dosya_silinmez(self):
        veri = self.db.read_bytes()
        os.chmod(self.db, 0)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                self.bak(fix_safe=True)
        finally:
            os.chmod(self.db, 0o600)
        self.assertEqual(self.db.read_bytes(), veri)


@unittest.skipIf(os.name == "nt", "simgesel bağ yetki ister")
class KirikBag(_Taban):
    def test_bildirilir_ve_denetim_biter(self):
        temiz = self.bak()
        d = next((self.root / "notes").rglob("*.md")).parent
        for ad, hedef in (("yok-dis.md", "/yok/boyle/not.md"), ("yok-ic.md", "olmayan.md"), ("dongu.md", "dongu.md")):
            for fix in (False, True):
                with self.subTest(ad, fix=fix):
                    bag = d / ad
                    os.symlink(hedef, bag)
                    try:
                        rep = self.bak(fix_safe=fix)
                        self.assertEqual([e for e in rep["errors"] if ad in e], rep["errors"])
                        self.assertEqual(len(rep["errors"]), 1)
                        self.assertIn("kırık simgesel bağ", rep["errors"][0])
                        self.assertEqual(rep["info"]["active"], temiz["info"]["active"])
                        self.assertEqual(rep["warnings"], temiz["warnings"])
                        self.assertEqual(os.readlink(bag), hedef)
                    finally:
                        bag.unlink()

    def test_not_kirik_baga_donusurse_indeksten_duser(self):
        p = next((self.root / "notes").rglob("*.md"))
        p.unlink()
        os.symlink("/yok/boyle/not.md", p)
        rep = self.bak()
        self.assertEqual(len(rep["errors"]), 1, rep["errors"])
        self.assertEqual(rep["info"]["active"], 39)

    def test_bozuk_indeks_ve_kirik_bag_birlikte(self):
        d = next((self.root / "notes").rglob("*.md")).parent
        os.symlink("/yok/boyle/not.md", d / "yok.md")
        self.db.write_bytes(b"cop" * 9000)
        rep = self.bak(fix_safe=True)
        self.assertTrue(any("yeniden kuruldu" in w for w in rep["warnings"]))
        self.assertTrue(rep["errors"] and all("yok.md" in e for e in rep["errors"]), rep["errors"])
        self.assertEqual(rep["info"]["active"], 40)


if __name__ == "__main__":
    unittest.main()
