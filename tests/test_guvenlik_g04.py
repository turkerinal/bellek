"""G-04: yerel TTS ucu (edge/ses_sunucu.py) — Host/Origin denetimi, isteğe bağlı belirteç, Content-Length tavanı,
iç hata metni istemciye dönmez."""
import http.client
import json
import socket
import unittest

from bellek.edge import ses_sunucu

from .test_ses import WorkerFixture, serve


def raw(port, method, path, headers=None, body=b"", timeout=5):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        h = {"Host": f"127.0.0.1:{port}", **(headers or {})}
        for k, v in h.items():
            c.putheader(k, v)
        c.endheaders(body)
        r = c.getresponse()
        return r.status, r.read()
    finally:
        c.close()


class SesSunucuGuvenlik(WorkerFixture):
    def setUp(self):
        super().setUp()
        self.srv, self.port = serve(ses_sunucu.Handler)
        self.saved_token = ses_sunucu.TOKEN
        ses_sunucu.TOKEN = ""
        self.body = json.dumps({"input": "Merhaba"}).encode()
        self.hdr = {"Content-Type": "application/json", "Content-Length": str(len(self.body))}

    def tearDown(self):
        ses_sunucu.TOKEN = self.saved_token
        self.srv.shutdown()
        self.srv.server_close()
        super().tearDown()

    def post(self, extra=None, body=None):
        body = self.body if body is None else body
        h = {"Content-Type": "application/json", "Content-Length": str(len(body)), **(extra or {})}
        return raw(self.port, "POST", "/v1/audio/speech", h, body)

    def test_loopback_host_and_no_origin_still_work(self):
        self.assertEqual(self.post()[0], 200)
        self.assertEqual(self.post({"Origin": f"http://localhost:{self.port}"})[0], 200)
        self.assertEqual(raw(self.port, "GET", "/health")[0], 200)

    def test_foreign_host_rejected_on_post_and_get(self):
        # DNS yeniden bağlama: tarayıcı Host'u saldırgan alan adıyla gönderir.
        self.assertEqual(self.post({"Host": "evil.example"})[0], 421)
        self.assertEqual(raw(self.port, "GET", "/health", {"Host": "evil.example"})[0], 421)
        self.assertEqual(raw(self.port, "GET", "/v1/models", {"Host": "evil.example:8890"})[0], 421)

    def test_foreign_origin_rejected(self):
        code, _ = self.post({"Origin": "https://evil.example"})
        self.assertEqual(code, 403)
        self.assertEqual(raw(self.port, "GET", "/health", {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.post({"Origin": "null"})[0], 403)

    def test_foreign_requests_never_reach_the_worker(self):
        self.post({"Origin": "https://evil.example"})
        self.assertIsNone(ses_sunucu._worker, "reddedilen istek modeli/çalışanı başlatmamalı")

    def test_negative_or_zero_or_huge_content_length_answered_not_hung(self):
        for cl, want in (("-1", 400), ("0", 400), ("abc", 400), (str(ses_sunucu.MAX_BODY + 1), 413)):
            code, _ = raw(self.port, "POST", "/v1/audio/speech",
                          {"Content-Type": "application/json", "Content-Length": cl}, b"", timeout=5)
            self.assertEqual(code, want, cl)

    def test_missing_content_length_rejected(self):
        s = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        try:
            s.sendall(f"POST /v1/audio/speech HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode())
            self.assertIn(b" 400 ", s.recv(200).split(b"\r\n")[0] + b" ")
        finally:
            s.close()

    def test_internal_error_text_not_returned(self):
        code, body = self.post(body=json.dumps({"input": "BOZUK"}).encode())
        self.assertEqual(code, 500)
        self.assertNotIn(b"bozuk", body.lower())
        self.assertNotIn(b"RuntimeError", body)
        self.assertIn("sunucu hatası".encode(), body)

    def test_bad_json_is_400_not_500_with_trace(self):
        code, body = self.post(body=b"{not json")
        self.assertEqual(code, 400)
        self.assertNotIn(b"Expecting", body)

    def test_optional_token_enforced_when_set(self):
        ses_sunucu.TOKEN = "s3cret-token-value"
        self.assertEqual(self.post()[0], 401)
        self.assertEqual(self.post({"Authorization": "Bearer yanlis"})[0], 401)
        self.assertEqual(self.post({"Authorization": "Bearer s3cret-token-value"})[0], 200)
        # Sağlık ucu belirteçsiz kalır (doctor/ses_api.health belirteç taşımaz); yalnız Host/Origin korur.
        self.assertEqual(raw(self.port, "GET", "/health")[0], 200)


if __name__ == "__main__":
    unittest.main()
