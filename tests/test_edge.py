"""PDF indeksleme, yerel ingest sunucusu, isteğe bağlı danışman, sohbet geçmişi içe aktarma."""

import http.client
import json
import os
import shutil
import threading
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from bellek import audit, index, recall

from .helpers import NOW, VaultCase, assert_mode, draft


def minimal_pdf(text: str) -> bytes:
    stream = f"BT /F1 18 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(f"{x:010d} 00000 n \n".encode() for x in offs)
    out += f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


@unittest.skipUnless(shutil.which("pdftotext"), "pdftotext yok")
class Pdf(VaultCase):
    def test_pdf_indexed_and_searchable(self):
        (self.root / "belgeler").mkdir()
        (self.root / "belgeler" / "rapor.pdf").write_bytes(minimal_pdf("Zeplin bakim raporu 2026"))
        index.catch_up(self.root, NOW)
        hits = recall.search(self.root, "zeplin bakım raporu", scope="global", now=NOW, log=False).hits
        self.assertEqual([h.id for h in hits], ["doc:belgeler/rapor.pdf"])

    def test_missing_tool_is_visible_error(self):
        (self.root / "x.pdf").write_bytes(minimal_pdf("deneme"))
        with mock.patch("shutil.which", return_value=None):
            index.catch_up(self.root, NOW)
        conn = index.connect(self.root)
        errs = [r[0] for r in conn.execute("SELECT error FROM index_errors")]
        conn.close()
        self.assertTrue(any("pdftotext" in e for e in errs))


if __name__ == "__main__":
    unittest.main()


class StaleRatioActiveOnly(unittest.TestCase):
    """Doctor bayat oranı yalnız aktif kayıtlarda ölçer; düzeltilen bayat kayıt oranı düşürür."""

    def test_superseded_stale_not_counted(self):
        import shutil, tempfile
        from pathlib import Path
        from bellek import vault, doctor
        tmp = Path(tempfile.mkdtemp(prefix="bellek-stale-"))
        try:
            root = vault.init_vault(tmp / "v")
            (root / "SURUM").write_text("0.1.0\n", encoding="utf-8", newline="")
            src = {"type": "file", "ref": "SURUM", "quote": "0.1.0"}
            old = vault.write(root, [vault.Draft(kind="fact", text="Sürüm 0.1.0.", source=src, entity="x", attribute="sürüm")],
                              now="2026-11-12T12:00:00Z", turn_id="t")
            old_id = old[0].id if hasattr(old[0], "id") else old[0]["id"]
            (root / "SURUM").write_text("0.2.0\n", encoding="utf-8", newline="")
            rep = doctor.check(root, "2026-11-12T12:01:00Z")
            self.assertEqual(rep["info"]["source_status"].get("stale"), 1)
            self.assertTrue(any("bayat kaynak" in w for w in rep["warnings"]))
            vault.write(root, [vault.Draft(kind="fact", text="Sürüm 0.2.0.", source={"type": "file", "ref": "SURUM", "quote": "0.2.0"},
                                           entity="x", attribute="sürüm", supersedes=[old_id])],
                        now="2026-11-12T12:02:00Z", turn_id="t")
            rep = doctor.check(root, "2026-11-12T12:03:00Z")
            self.assertEqual(rep["info"]["source_status"], {"fresh": 1})
            self.assertFalse(any("bayat kaynak" in w for w in rep["warnings"]))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
