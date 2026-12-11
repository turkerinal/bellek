"""G-06/G-07: danışman ve gece LLM çağrıları yönlendirmeyi takip etmez (Authorization başka adrese gitmez) ve
anahtar taşıyan istek yerel olmayan düz `http://` hedefe gitmez; `mcp-kopru --url` aynı kuralı uygular."""
import http.server
import json
import os
import threading
import unittest
from unittest import mock

from bellek import gece, llm
from bellek.edge import advisor


class _H(http.server.BaseHTTPRequestHandler):
    seen: list = []
    redirect_to: str | None = None

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        type(self).seen.append(self.headers.get("Authorization"))
        if type(self).redirect_to:
            self.send_response(302)  # 302: urllib POST'u GET'e çevirip Authorization'ı taşır
            self.send_header("Location", type(self).redirect_to)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = json.dumps({"choices": [{"message": {"content": '{"verdict":"supported","reason":"x"}'}}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        type(self).seen.append(self.headers.get("Authorization"))
        self.send_response(200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *a):
        pass


def server(redirect_to=None):
    h = type("H", (_H,), {"seen": [], "redirect_to": redirect_to})
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, h


class Danisman(unittest.TestCase):
    def test_redirect_is_not_followed_and_key_not_forwarded(self):
        dst, dh = server()
        src, sh = server(redirect_to=f"http://127.0.0.1:{dst.server_address[1]}/v1/chat/completions")
        try:
            cfg = {"base_url": f"http://127.0.0.1:{src.server_address[1]}/v1", "model": "m", "api_key_env": "G06_KEY"}
            with mock.patch.dict(os.environ, {"G06_KEY": "gizli-g06"}):
                r = advisor.advise("iddia", ["alıntı"], cfg=cfg, timeout=5)
            self.assertEqual(r["status"], "error", r)
            self.assertEqual(dh.seen, [], "yönlendirme takip edilip Authorization hedefe gitmemeli")
            self.assertEqual(sh.seen, ["Bearer gizli-g06"])
        finally:
            src.shutdown(); dst.shutdown(); src.server_close(); dst.server_close()

    def test_plain_http_to_non_loopback_refused_before_any_request(self):
        cfg = {"base_url": "http://llm.example.test/v1", "model": "m", "api_key_env": "G06_KEY"}
        with mock.patch.dict(os.environ, {"G06_KEY": "gizli-g06"}), \
                mock.patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("istek atılmamalı")):
            r = advisor.advise("iddia", ["alıntı"], cfg=cfg, timeout=5)
        self.assertEqual(r["status"], "error", r)
        self.assertIn("https", r["error"])
        self.assertNotIn("gizli-g06", json.dumps(r))

    def test_https_and_loopback_http_still_accepted(self):
        srv, h = server()
        try:
            cfg = {"base_url": f"http://127.0.0.1:{srv.server_address[1]}/v1", "model": "m", "api_key_env": "G06_KEY"}
            with mock.patch.dict(os.environ, {"G06_KEY": "k"}):
                self.assertEqual(advisor.advise("c", ["q"], cfg=cfg, timeout=5)["status"], "advice")
        finally:
            srv.shutdown(); srv.server_close()


class BaseUrl(unittest.TestCase):
    def test_helper(self):
        for ok in ("https://llm.example/v1", "http://127.0.0.1:8080/v1", "http://localhost/v1", "http://[::1]:9/v1"):
            self.assertTrue(llm.base_guvenli(ok), ok)
        for bad in ("http://llm.example/v1", "http://10.0.0.5/v1", "ftp://x/v1", "file:///etc/passwd", "javascript:1", ""):
            self.assertFalse(llm.base_guvenli(bad), bad)

    def test_llm_config_rejects_plain_http_remote(self):
        env = {"BELLEK_LLM_KEY": "k", "BELLEK_LLM_BASE": "http://llm.example/v1", "BELLEK_LLM_CLI": "",
               "BELLEK_LLM_CHAIN": ""}
        with mock.patch.dict(os.environ, env):
            with self.assertRaises(llm.LLMUnavailable) as cm:
                llm.load_config()
        self.assertIn("https", str(cm.exception))

    def test_gece_parse_base_url_rejects_plain_http_remote_but_not_loopback(self):
        with self.assertRaises(gece.GeceError):
            gece.parse_base_url("http://llm.example/v1")
        self.assertEqual(gece.parse_base_url("http://127.0.0.1:11434/v1")[1], "http")
        self.assertEqual(gece.parse_base_url("https://llm.example/v1")[1], "https")

    def test_mcp_kopru_refuses_plain_http_remote_with_headers(self):
        from bellek import cli
        with mock.patch("bellek.edge.mcp_kopru.Kopru") as k:
            rc = cli.main(["mcp-kopru", "--url", "http://mcp.example/x", "--header", "Authorization=Bearer abc"])
        self.assertEqual(rc, 1)
        k.assert_not_called()
        with mock.patch("bellek.edge.mcp_kopru.Kopru") as k:
            k.return_value.calis.return_value = 0
            self.assertEqual(cli.main(["mcp-kopru", "--url", "http://127.0.0.1:9/x", "--header", "A=b"]), 0)
            self.assertEqual(cli.main(["mcp-kopru", "--url", "https://mcp.example/x", "--header", "A=b"]), 0)


if __name__ == "__main__":
    unittest.main()
