"""`bellek gizlilik --temizle`in satır düzeyi maskelemesi (`_redact_jsonl_blob`) ve commit ayrıştırıcısı.

Geçmiş yeniden yazıldığı için maskeleme, sır taşımayan satıra bayt bayt dokunmamalı; satır numarası gerçek satırı
göstermeli; satır sonu biçimi korunmalı. Değerler uydurmadır.
"""

import json
import unittest

from bellek import gizlilik

TOK = "ghp_" + "a" * 36


def _satir(obj) -> bytes:
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


class JsonlMaskeleme(unittest.TestCase):
    def test_sirsiz_icerik_aynen_doner(self):
        raw = _satir({"a": 1}) + b"\n" + _satir({"b": "x"}) + b"\n"
        self.assertEqual(gizlilik._redact_jsonl_blob(raw, "log/x.jsonl"), (raw, []))

    def test_utf8_olmayan_komsu_satir_bayt_bayt_kalir(self):
        bozuk = b"\xff\xfe eski satir"
        raw = bozuk + b"\n" + _satir({"t": TOK}) + b"\n"
        out, yer = gizlilik._redact_jsonl_blob(raw, "log/x.jsonl")
        self.assertTrue(out.startswith(bozuk + b"\n"), out)
        self.assertNotIn(TOK.encode(), out)
        self.assertEqual(yer, [{"path": "log/x.jsonl", "line": 2, "pattern": "github_token"}])

    def test_json_icindeki_satir_ayiricisi_satiri_bolmez(self):
        raw = _satir({"a": "x y", "t": TOK}) + b"\n" + _satir({"z": 1}) + b"\n"
        out, yer = gizlilik._redact_jsonl_blob(raw, "log/x.jsonl")
        self.assertEqual([y["line"] for y in yer], [1])
        satirlar = out.split(b"\n")
        self.assertEqual(json.loads(satirlar[0])["a"], "x y")
        self.assertEqual(json.loads(satirlar[0])["t"], "[GIZLI]")
        self.assertEqual(satirlar[1], _satir({"z": 1}))

    def test_satir_sonlari_korunur(self):
        for eol in (b"\n", b"\r\n", b"\r"):
            with self.subTest(eol=eol):
                raw = _satir({"t": TOK}) + eol + _satir({"z": 1}) + eol
                out, _ = gizlilik._redact_jsonl_blob(raw, "log/x.jsonl")
                parca = out.split(eol)
                self.assertEqual(len(parca), 3, out)
                self.assertEqual(json.loads(parca[0])["t"], "[GIZLI]")
                self.assertEqual(parca[1], _satir({"z": 1}))

    def test_son_satir_sonu_yoksa_eklenmez(self):
        out, _ = gizlilik._redact_jsonl_blob(_satir({"t": TOK}), "log/x.jsonl")
        self.assertFalse(out.endswith(b"\n"))
        self.assertEqual(json.loads(out)["t"], "[GIZLI]")

    def test_json_olmayan_satir_duz_metin_olarak_maskelenir(self):
        out, yer = gizlilik._redact_jsonl_blob(f"duz {TOK} metin\n".encode(), "log/x.jsonl")
        self.assertEqual(out, b"duz [GIZLI] metin\n")
        self.assertEqual(len(yer), 1)

    def test_ic_ice_deger_ve_anahtar_maskelenir(self):
        out, _ = gizlilik._redact_jsonl_blob(_satir({TOK: [{"x": TOK}], "n": 2}) + b"\n", "log/x.jsonl")
        obj = json.loads(out)
        self.assertEqual(obj, {"[GIZLI]": [{"x": "[GIZLI]"}], "n": 2})

    def test_ikili_icerik_dokunulmaz(self):
        raw = b"\0" + TOK.encode()
        self.assertEqual(gizlilik._redact_jsonl_blob(raw, "log/x.jsonl"), (raw, []))

    def test_izlenen_gunluk_yolu(self):
        self.assertTrue(gizlilik._is_tracked_log_jsonl("log/2026-12.jsonl"))
        self.assertFalse(gizlilik._is_tracked_log_jsonl("log/alt/x.jsonl"))
        self.assertFalse(gizlilik._is_tracked_log_jsonl("notes/x.jsonl"))


class CommitAyristirma(unittest.TestCase):
    def test_baslik_ve_ileti(self):
        raw = (b"tree " + b"a" * 40 + b"\nparent " + b"b" * 40 + b"\nparent " + b"c" * 40 +
               b"\nauthor Ornek Kisi <kisi@example.invalid> 1700000000 +0300"
               b"\ncommitter Ornek Kisi <kisi@example.invalid> 1700000001 +0000\n\nileti\n\ngovde\n")
        tree, ebeveyn, env, ileti = gizlilik._parse_commit(raw)
        self.assertEqual(tree, "a" * 40)
        self.assertEqual(ebeveyn, ["b" * 40, "c" * 40])
        self.assertEqual(env["GIT_AUTHOR_DATE"], "1700000000 +0300")
        self.assertEqual(env["GIT_COMMITTER_EMAIL"], "kisi@example.invalid")
        self.assertEqual(ileti, b"ileti\n\ngovde\n")

    def test_bozuk_commit_reddedilir(self):
        for raw in (b"tree x", b"parent y\n\nileti"):
            with self.subTest(raw=raw), self.assertRaises(gizlilik.GizlilikError):
                gizlilik._parse_commit(raw)


if __name__ == "__main__":
    unittest.main()
