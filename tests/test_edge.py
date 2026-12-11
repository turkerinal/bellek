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

from bellek import audit, backfill, index, recall
from bellek.edge import advisor, serve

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


class Serve(VaultCase):
    def setUp(self):
        super().setUp()
        self.tok = serve.ensure_token(self.root)
        assert_mode(self, self.root / ".bellek/serve-token", 0o600)
        ready = threading.Event()
        holder = {}

        def run():
            serve.serve(self.root, 0, ready=lambda h: (holder.__setitem__("h", h), ready.set()))
        self.t = threading.Thread(target=run, daemon=True)
        self.t.start()
        ready.wait(10)
        self.httpd = holder["h"]
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def tearDown(self):
        self.httpd.shutdown()
        self.t.join(10)
        super().tearDown()

    def call(self, path, body=None, token=None):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Bearer {token or self.tok}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def test_auth_write_recall(self):
        self.assertEqual(self.httpd.server_address[0], "127.0.0.1")
        self.assertEqual(self.call("/recall?q=x", token="yanlis")[0], 401)
        code, r = self.call("/write", {"kind": "fact", "text": "Web kırpıcıdan gelen not: liman açık.",
                                       "source": {"type": "url", "ref": "https://ornek.org/a"}, "tags": ["web"]})
        self.assertEqual((code, r["status"]), (200, "written"))
        code, res = self.call("/recall?q=liman%20a%C3%A7%C4%B1k")
        self.assertEqual(res["hits"][0]["id"], r["id"])
        code, bad = self.call("/write", {"kind": "fact", "text": "x", "source": {"type": "tool", "ref": ""}})
        self.assertEqual(code, 422)
        code, bad = self.call("/write", {"kind": "fact", "text": "sahte kullanıcı", "authored_by": "user",
                                         "source": {"type": "tool", "ref": "a"}})
        self.assertEqual(code, 400, "authored_by sunucudan kabul edilmez")


    # --- ham istek yardımcıları: başlıkları urllib'in düzeltemeyeceği biçimde gönderir ---
    def raw(self, method, path, headers=None, body=b"", host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        try:
            conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            hdrs = {"Host": host if host is not None else f"127.0.0.1:{self.httpd.server_address[1]}",
                    "Authorization": f"Bearer {self.tok}", **(headers or {})}
            for k, v in hdrs.items():
                if v is not None:
                    conn.putheader(k, v)
            conn.endheaders(body or None)
            with conn.getresponse() as r:
                data = r.read()
                return r.status, (json.loads(data) if data else None)
        finally:
            conn.close()

    def post(self, obj, **headers):
        body = json.dumps(obj).encode() if not isinstance(obj, bytes) else obj
        return self.raw("POST", "/write", {"Content-Length": str(len(body)), **headers}, body)

    def test_empty_or_malformed_bearer_never_passes(self):
        for auth in ("Bearer ", "Bearer", "Bearer    ", "", "Basic " + self.tok, self.tok, b"Bearer \xc5\x9f" + self.tok[1:].encode(),
                     "Bearer " + self.tok[:-1], "Bearer " + self.tok + "x"):
            self.assertEqual(self.raw("GET", "/recall?q=x", {"Authorization": auth})[0], 401, repr(auth))
        self.assertEqual(self.raw("GET", "/recall?q=x", {"Authorization": f"bearer  {self.tok} "})[0], 200)
        self.assertEqual(self.raw("GET", "/health")[0], 200, "sunucu ayakta")

    def test_content_length_validated(self):
        ok = json.dumps({"kind": "fact", "text": "uzunluk", "source": {"type": "tool", "ref": "t:1"}}).encode()
        for cl, code in (("abc", 400), ("-1", 400), ("+5", 400), ("1_0", 400), (" ", 400), ("0", 413),
                         (str(serve.MAX_BODY + 1), 413), ("99999999999999999999", 400), (None, 411)):
            self.assertEqual(self.raw("POST", "/write", {"Content-Length": cl}, ok if cl is None else b"")[0], code, cl)
        self.assertEqual(self.raw("POST", "/write", {"Transfer-Encoding": "chunked"}, b"0\r\n\r\n")[0], 411)
        self.assertEqual(self.post(ok)[0], 200, "meşru yazım bozulmadı")

    def test_short_body_and_bad_json(self):
        import socket
        with socket.create_connection(("127.0.0.1", self.httpd.server_address[1]), timeout=10) as s:
            s.sendall((f"POST /write HTTP/1.1\r\nHost: 127.0.0.1\r\nAuthorization: Bearer {self.tok}\r\n"
                       "Content-Length: 100\r\n\r\n{\"kind\"").encode())
            s.shutdown(socket.SHUT_WR)
            data = s.makefile("rb").read()
        self.assertTrue(data.startswith(b"HTTP/1.0 400"), data[:40])
        for body in (b"[1, 2]", b"\"metin\"", b"null", b"42", b"{bozuk", "{\"a\":\"\xff\"}".encode("latin-1"),
                     b"[" * 100000):
            code, r = self.post(body)
            self.assertEqual(code, 400, body[:20])
            self.assertIn("error", r)

    def test_field_types_reported_all_at_once(self):
        code, r = self.post({"kind": 5, "text": ["x"], "source": "s", "supersedes": "2026-01-01-a", "tags": "web",
                             "entity": {"a": 1}, "authored_by": "user", "_user_verified": True})
        self.assertEqual(code, 400)
        f = r["fields"]
        for want in ("kind: metin olmalı", "text: metin olmalı",
                     "source: nesne olmalı", "supersedes: metin listesi olmalı", "tags: metin listesi olmalı",
                     "entity: metin olmalı", "authored_by: bilinmeyen alan", "_user_verified: bilinmeyen alan"):
            self.assertIn(want, f)
        code, r = self.post({"text": "x", "source": {"type": 1, "ref": None, "quote": 3, "verified_at": "x"}})
        self.assertEqual(code, 400)
        self.assertEqual(sorted(r["fields"]), sorted(["kind: eksik", "source.type: metin olmalı", "source.ref: eksik",
                                                      "source.quote: metin olmalı", "source.verified_at: bilinmeyen alan"]))
        code, r = self.post({"kind": "fact", "text": "liste alanları", "source": {"type": "tool", "ref": "t:2"},
                             "tags": ["a", 3]})
        self.assertEqual((code, r["fields"]), (400, ["tags: metin listesi olmalı"]))
        code, r = self.post({"kind": "fact", "text": "Boş isteğe bağlı alanlar geçer.", "scope": None, "body": None,
                             "source": {"type": "tool", "ref": "t:3"}, "supersedes": [], "tags": ["web"]})
        self.assertEqual((code, r["status"]), (200, "written"))

    def test_unexpected_error_is_500_json_without_leak(self):
        with mock.patch.object(serve.recall, "search", side_effect=RuntimeError("/home/gizli/yol iz")):
            code, r = self.raw("GET", "/recall?q=x")
        self.assertEqual((code, r), (500, {"error": "iç hata"}))
        self.assertTrue(any(c["name"] == "failopen_total" and c["labels"].get("where") == "serve"
                            for c in audit.read_counters(self.root)))
        self.assertEqual(self.raw("GET", "/recall?q=x")[0], 200, "sunucu düşmedi")
        self.assertEqual(self.raw("GET", "/recall?q=x&scope=K%C3%B6t%C3%BC%0A")[0], 400)
        self.assertEqual(self.raw("GET", "/recall?q=x&mode=hepsi")[0], 400)

    def test_host_and_origin(self):
        port = self.httpd.server_address[1]
        for host in ("evil.example", f"evil.example:{port}", "127.0.0.1.nip.io", ""):
            self.assertEqual(self.raw("GET", "/health", host=host)[0], 421, host)
        self.assertEqual(self.raw("GET", "/health", {"Host": None}, host=" ")[0], 421)
        for host in (f"localhost:{port}", f"[::1]:{port}", "127.0.0.1"):
            self.assertEqual(self.raw("GET", "/recall?q=x", host=host)[0], 200, host)
        for origin in ("https://evil.example", "null", "http://127.0.0.1.evil.example"):
            self.assertEqual(self.raw("GET", "/recall?q=x", {"Origin": origin})[0], 403, origin)
        for origin in ("chrome-extension://abcdef", "moz-extension://x", f"http://localhost:{port}"):
            self.assertEqual(self.raw("GET", "/recall?q=x", {"Origin": origin})[0], 200, origin)

    def test_concurrency_limit(self):
        with mock.patch.object(serve, "MAX_CONCURRENT", 0):
            H = serve.make_handler(self.root, self.tok)
        srv = serve.ThreadingHTTPServer(("127.0.0.1", 0), H)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(f"http://127.0.0.1:{srv.server_address[1]}/health", timeout=10)
            self.assertEqual(cm.exception.code, 503)
            cm.exception.close()
        finally:
            srv.shutdown()
            srv.server_close()


class ServeToken(VaultCase):
    def p(self):
        return serve.token_path(self.root)

    def test_empty_or_blank_token_file_regenerated(self):
        self.p().parent.mkdir(parents=True, exist_ok=True)
        for junk in ("", "\n", "   \n\t"):
            self.p().write_text(junk, encoding="utf-8", newline="")
            os.chmod(self.p(), 0o644)
            tok = serve.ensure_token(self.root)
            self.assertRegex(tok, r"^[A-Za-z0-9_-]{43}$")
            self.assertEqual(self.p().read_text(encoding="utf-8").strip(), tok)
            if os.name != "nt":
                self.assertEqual(self.p().stat().st_mode & 0o777, 0o600)
        self.assertEqual(serve.ensure_token(self.root), tok, "geçerli belirteç korunur")

    def test_weak_loose_or_linked_token_refused(self):
        self.p().parent.mkdir(parents=True, exist_ok=True)
        self.p().write_text("kisa\n", encoding="utf-8", newline="")
        os.chmod(self.p(), 0o600)
        with self.assertRaises(serve.TokenError):
            serve.ensure_token(self.root)
        with self.assertRaises(serve.TokenError):
            serve.serve(self.root, 0)  # soket açılmadan reddeder
        self.p().write_text("a" * 40 + " b\n", encoding="utf-8", newline="")
        with self.assertRaises(serve.TokenError):
            serve.ensure_token(self.root)
        if os.name != "nt":
            self.p().write_text("A" * 43 + "\n", encoding="utf-8", newline="")
            os.chmod(self.p(), 0o640)
            with self.assertRaises(serve.TokenError) as cm:
                serve.ensure_token(self.root)
            self.assertIn("gevşek", str(cm.exception))
            os.chmod(self.p(), 0o600)
            self.assertEqual(serve.ensure_token(self.root), "A" * 43)
            self.p().unlink()
            other = self.tmp / "baska"
            other.write_text("B" * 43 + "\n", encoding="utf-8", newline="")
            os.chmod(other, 0o600)
            os.symlink(other, self.p())
            with self.assertRaises(serve.TokenError):
                serve.ensure_token(self.root)

    def test_interrupted_generation_leaves_no_file(self):
        with mock.patch("os.fsync", side_effect=OSError("disk dolu")):
            with self.assertRaises(OSError):
                serve.ensure_token(self.root)
        self.assertFalse(self.p().exists())
        self.assertEqual(list(self.p().parent.glob("*.tmp")), [])
        tok = serve.ensure_token(self.root)
        self.assertTrue(tok)

    def test_handler_refuses_empty_token(self):
        for bad in ("", " ", "kisa", None):
            with self.assertRaises(serve.TokenError):
                serve.make_handler(self.root, bad)

    def test_cli_serve_refuses_loose_token(self):
        if os.name == "nt":
            self.skipTest("POSIX izinleri")
        self.p().parent.mkdir(parents=True, exist_ok=True)
        self.p().write_text("A" * 43 + "\n", encoding="utf-8", newline="")
        os.chmod(self.p(), 0o644)
        import subprocess, sys
        from pathlib import Path
        bin_ = Path(__file__).resolve().parents[1] / "bin" / "bellek"
        r = subprocess.run([sys.executable, str(bin_), "serve", "--port", "0"], capture_output=True, text=True,
                           timeout=30, stdin=subprocess.DEVNULL, env={**os.environ, "BELLEK_VAULT": str(self.root)})
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertIn("gevşek", r.stderr)


class Advisor(unittest.TestCase):
    def test_disabled_without_config(self):
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/nonexistent-bellek"}):
            self.assertEqual(advisor.advise("iddia", ["alıntı"])["status"], "disabled")

    def test_mock_endpoint_advice_only_and_private_stripped(self):
        seen = {}

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                return

            def do_POST(self):
                seen["body"] = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                seen["auth"] = self.headers.get("Authorization")
                out = json.dumps({"choices": [{"message": {"content": '{"verdict": "supported", "reason": "alıntı destekliyor"}'}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(out)))
                self.end_headers()
                self.wfile.write(out)

        srv = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.handle_request, daemon=True).start()
        cfg = {"base_url": f"http://127.0.0.1:{srv.server_address[1]}/v1", "model": "m", "api_key_env": "BELLEK_TEST_KEY"}
        with mock.patch.dict(os.environ, {"BELLEK_TEST_KEY": "k"}):
            out = advisor.advise("Port 2222 <private>parola</private>", ["Port 2222 olarak ayarlandı."], cfg)
        srv.server_close()
        self.assertEqual(out["verdict"], "supported")
        self.assertTrue(out["advisory_only"])
        self.assertNotIn("parola", json.dumps(seen["body"], ensure_ascii=False))
        self.assertEqual(seen["auth"], "Bearer k")


class Backfill(VaultCase):
    def test_transcript_to_episode_idempotent(self):
        d = self.tmp / "tr"
        d.mkdir()
        lines = [
            {"type": "user", "sessionId": "abc12345", "cwd": "/x", "timestamp": "2026-11-10T10:00:00Z",
             "message": {"role": "user", "content": "Sunucu kurulumunu yapalım <private>şifre</private>"}},
            {"type": "user", "sessionId": "abc12345", "isMeta": True, "message": {"role": "user", "content": "<command-name>x"}},
            {"type": "assistant", "sessionId": "abc12345", "timestamp": "2026-11-10T10:05:00Z",
             "message": {"content": [{"type": "tool_use", "name": "Edit", "input": {"file_path": "/x/a.py"}}]}},
        ]
        (d / "s.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\nbozuk satır\n", encoding="utf-8", newline="")
        res = backfill.run(self.root, d, now=NOW)
        self.assertEqual((res["sessions"], res["written"]), (1, 1))
        txt = next((self.root / "notes").rglob("*.md")).read_text(encoding="utf-8")
        self.assertIn("Sunucu kurulumunu", txt)
        self.assertIn("/x/a.py", txt)
        self.assertNotIn("şifre", txt)
        self.assertEqual(backfill.run(self.root, d, now="2026-11-13T00:00:00Z")["noop"], 1)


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
