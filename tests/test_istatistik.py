"""Model/efor/kota istatistiği (`bellek/istatistik.py`, `bellek istatistik`).

Kaynaklar sahte ama gerçek biçimde üretilir: Claude Code dökümü (JSONL), Codex dökümü (JSONL), OpenCode 2
veritabanı (`session_v2`, `session_message`). Denetlenen: çift sayım yok (imleç, akış parçaları, Claude Agent SDK
kopyası, bitmemiş alt ajan adımı), bilinmeyen efor uydurulmaz, model değişim nedeni yalnız kanıtla verilir, sohbet
metni ve kullanıcı tanımlı sağlayıcı adı günlüğe yazılmaz, kanca hatası turu bozmaz.
"""
import contextlib
import io
import json
import os
import sqlite3
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from bellek import cli, istatistik
from bellek.hosts import hook

from .helpers import NOW, VaultCase

GIZLI = "GIZLI-SOHBET-METNI-7Q"
SIFIRLAMA = 4102444800  # 2100-01-01: pencere açık


def _cc(uuid, ts, model, msg_id, effort=None, side=False, entry="cli", **kw):
    d = {"type": "assistant", "uuid": uuid, "timestamp": ts, "isSidechain": side, "entrypoint": entry,
         "message": {"id": msg_id, "model": model, "content": [{"type": "text", "text": GIZLI}],
                     "usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 100,
                               "cache_creation_input_tokens": 20}}}
    if effort:
        d["effort"] = effort
    d.update(kw)
    return json.dumps(d)


def _cc_ret(uuid, ts):
    return json.dumps({"type": "assistant", "uuid": uuid, "timestamp": ts, "isApiErrorMessage": True,
                       "error": "rate_limit", "quotaLimits": {"rateLimitType": "five_hour", "resetsAt": SIFIRLAMA},
                       "message": {"model": "<synthetic>", "content": [{"type": "text", "text": GIZLI}]}})


class Base(VaultCase):
    def setUp(self):
        super().setUp()
        self.log = self.root / "log" / istatistik.DOSYA

    def satirlar(self, t=None):
        if not self.log.is_file():
            return []
        rows = [json.loads(x) for x in self.log.read_text(encoding="utf-8").splitlines()]
        return [r for r in rows if t is None or r["t"] == t]


class Claude(Base):
    def setUp(self):
        super().setUp()
        self.tr = self.tmp / "oturum.jsonl"
        self.tr.write_text("\n".join([
            json.dumps({"type": "user", "message": {"content": GIZLI}}),
            _cc("u1", "2026-12-20T10:00:00Z", "claude-opus-5-5", "m1", "high"),
            _cc("u2", "2026-12-20T10:00:01Z", "claude-opus-5-5", "m1", "high"),  # aynı yanıtın akış parçası
            _cc("u3", "2026-12-20T10:00:02Z", "claude-haiku-5-5", "m2", side=True),  # alt ajan
            _cc("u4", "2026-12-20T10:00:03Z", "opus", "m3", entry="sdk-ts"),  # OpenCode claude-agent kopyası
            _cc_ret("u5", "2026-12-20T10:00:04Z"),
            _cc("u6", "2026-12-20T10:01:00Z", "claude-sonnet-5-5", "m4"),  # efor alanı yok
        ]) + "\n", encoding="utf-8", newline="")
        self.st = {"key": "oturum1"}

    def tur(self):
        return istatistik.tur_sonu(self.root, "claude", {"transcript_path": str(self.tr)}, self.st, NOW)

    def test_adimlar_gecis_ret_ve_mahremiyet(self):
        self.assertTrue(self.tur())
        adim = {(r["r"], r["m"]): r for r in self.satirlar("adim")}
        self.assertEqual(set(adim), {("kok", "claude-opus-5-5"), ("alt", "claude-haiku-5-5"),
                                     ("kok", "claude-sonnet-5-5")})
        opus = adim[("kok", "claude-opus-5-5")]
        self.assertEqual((opus["n"], opus["e"], opus["kota_hata"], opus["tok"]), (1, "high", 1, [10, 5, 0, 100, 20]))
        self.assertIsNone(adim[("kok", "claude-sonnet-5-5")]["e"], "bilinmeyen efor uydurulmaz")
        self.assertEqual([(r["pen"], r["tip"]) for r in self.satirlar("red")], [("5s", "rate_limit")])
        gecis = self.satirlar("gecis")
        self.assertEqual([(g["m0"], g["m1"], g["neden"]) for g in gecis],
                         [("claude-opus-5-5", "claude-sonnet-5-5", "kota")])
        metin = self.log.read_text(encoding="utf-8")
        self.assertNotIn(GIZLI, metin)
        self.assertNotIn(str(self.tmp), metin)

    def test_imlec_cift_saymaz(self):
        self.tur()
        once = len(self.satirlar())
        self.tur()
        self.assertEqual(len(self.satirlar()), once, "yeni satır yoksa günlük büyümez")
        with self.tr.open("a", encoding="utf-8") as f:
            f.write(_cc("u7", "2026-12-20T10:02:00Z", "claude-sonnet-5-5", "m5", "low") + "\n")
        self.tur()
        yeni = self.satirlar()[once:]
        self.assertEqual([(r["t"], r.get("m"), r.get("n")) for r in yeni if r["t"] == "adim"],
                         [("adim", "claude-sonnet-5-5", 1)])
        self.assertEqual([g["neden"] for g in yeni if g["t"] == "gecis"], ["efor"])

    def test_imlec_degismezse_false_ilerlerse_true(self):
        self.assertTrue(self.tur())
        self.assertFalse(self.tur(), "yeni satır yoksa durum değişmez, gereksiz kayıt olmaz")
        # Adım üretmeyen satır yine de imleci ilerletir: durum değiştiği için True dönmeli (imleç kaybolmaz)
        with self.tr.open("a", encoding="utf-8") as f:
            f.write(json.dumps({"type": "user", "message": {"content": "merhaba"}}) + "\n")
        self.assertTrue(self.tur())
        self.assertFalse(self.tur())

    def test_buyuk_dokum_atlanir(self):
        with mock.patch.object(istatistik, "OKUMA_TAVANI", 10):
            self.tur()
        self.assertEqual(self.satirlar("adim"), [])
        self.assertEqual([r["neden"] for r in self.satirlar("atla")], ["buyuk"])
        self.tur()  # imleç sona alındı: eski içerik sonradan da okunmaz
        self.assertEqual(self.satirlar("adim"), [])


class Codex(Base):
    def test_efor_kota_ve_ayni_turda_kota_olasi(self):
        tr = self.tmp / "codex.jsonl"

        def tc(model, effort):
            return json.dumps({"type": "turn_context", "payload": {"model": model, "effort": effort}})

        def tok(ts, pct):
            return json.dumps({"type": "event_msg", "timestamp": ts, "payload": {
                "type": "token_count", "info": {"last_token_usage": {
                    "input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 50,
                    "reasoning_output_tokens": 20}},
                "rate_limits": {"primary": {"used_percent": pct, "window_minutes": 300, "resets_at": SIFIRLAMA},
                                "secondary": {"used_percent": 10.0, "window_minutes": 10080}}}})
        tr.write_text("\n".join([tc("gpt-a", "medium"), tok("2026-12-20T10:00:00Z", 97.0),
                                 tc("gpt-b", "low"), tok("2026-12-20T10:01:00Z", 1.0)]) + "\n", encoding="utf-8", newline="")
        istatistik.tur_sonu(self.root, "codex", {"transcript_path": str(tr)}, {"key": "cx"}, NOW)
        adim = {r["m"]: r for r in self.satirlar("adim")}
        self.assertEqual((adim["gpt-a"]["e"], adim["gpt-a"]["tok"]), ("medium", [200, 30, 20, 800, 0]))
        self.assertEqual([g["neden"] for g in self.satirlar("gecis")], ["kota-olasi"],
                         "≥%95 kota aynı turdaki geçişten önce görüldü")
        kota = {(r["pen"], r["y"]) for r in self.satirlar("kota")}
        self.assertIn(("5s", 0.97), kota)
        self.assertIn(("7g", 0.1), kota)


class OpenCode(Base):
    def setUp(self):
        super().setUp()
        self.db = self.tmp / "opencode.db"
        con = sqlite3.connect(self.db)
        con.executescript("""
            CREATE TABLE session_v2 (id text PRIMARY KEY, parent_id text);
            CREATE TABLE session_message (id text PRIMARY KEY, session_id text, type text, time_created integer,
                                          seq integer, data text);
            INSERT INTO session_v2 VALUES ('ses_kok', NULL), ('ses_alt', 'ses_kok'), ('ses_baska', NULL);""")
        con.commit()
        con.close()
        self.seq = 0
        p = mock.patch.dict(os.environ, {"BELLEK_OPENCODE_DB": str(self.db)})
        p.start()
        self.addCleanup(p.stop)
        self.st = {"key": "oc1"}

    def ekle(self, mid, sid, ts, tip="assistant", saglayici="benim-sirket", model="m-1", variant=None, bitti=True,
             hata=None, rl=None):
        self.seq += 1
        d = {"model": {"providerID": saglayici, "id": model, "variant": variant}, "content": GIZLI,
             "tokens": {"input": 3, "output": 2, "reasoning": 1, "cache": {"read": 7, "write": 0}},
             "time": {"created": ts, **({"completed": ts + 1} if bitti else {})}}
        if hata:
            d["error"] = hata
        if rl:
            d["native"] = {"rateLimit": {"unifiedWindows": rl}}
        con = sqlite3.connect(self.db)
        con.execute("INSERT OR REPLACE INTO session_message VALUES (?,?,?,?,?,?)",
                    (mid, sid, tip, ts, self.seq, json.dumps(d)))
        con.commit()
        con.close()

    def tur(self):
        return istatistik.tur_sonu(self.root, "opencode", {"session_id": "ses_kok"}, self.st, NOW)

    def test_alt_ajan_bitmemis_adim_bir_kez_sayilir(self):
        self.ekle("a1", "ses_kok", 1000, variant="high")
        self.ekle("c1", "ses_alt", 1100, bitti=False)
        self.ekle("a2", "ses_kok", 1200, variant="high")
        self.ekle("x1", "ses_baska", 1300)  # başka kök oturum: sayılmaz
        self.tur()
        self.assertEqual(sum(r["n"] for r in self.satirlar("adim")), 2)
        self.ekle("c1", "ses_alt", 1100)  # alt ajan adımı bitti
        self.tur()
        self.tur()
        adim = self.satirlar("adim")
        self.assertEqual(sum(r["n"] for r in adim if r["r"] == "kok"), 2, "kök adımlar yeniden sayılmaz")
        self.assertEqual(sum(r["n"] for r in adim if r["r"] == "alt"), 1)

    def test_elle_ve_kota_nedeni_takma_ad(self):
        self.ekle("a1", "ses_kok", 1000, model="m-1", rl={"five_hour": {"utilization": 0.4, "resetsAt": SIFIRLAMA}})
        self.ekle("s1", "ses_kok", 1100, tip="model-switched")
        self.ekle("a2", "ses_kok", 1200, saglayici="opencode-go", model="m-2",
                  hata={"type": "provider.go-limit", "message": GIZLI})
        self.ekle("a3", "ses_kok", 1300, saglayici="openai", model="m-3", variant="xhigh")
        self.tur()
        self.assertEqual([(g["m1"], g["neden"]) for g in self.satirlar("gecis")], [("m-2", "elle"), ("m-3", "kota")])
        metin = self.log.read_text(encoding="utf-8")
        self.assertNotIn("benim-sirket", metin)
        self.assertNotIn(GIZLI, metin)
        havuzlar = {r["p"] for r in self.satirlar("adim")}
        self.assertEqual(len([h for h in havuzlar if h.startswith("ozel-")]), 1)
        self.assertIn("opencode-go", havuzlar)
        self.assertEqual([(r["pen"], r["y"]) for r in self.satirlar("kota")], [("5s", 0.4)])
        self.assertEqual([r["tip"] for r in self.satirlar("red")], ["provider.go-limit"])

    def test_veritabani_yoksa_sessiz(self):
        self.db.unlink()
        self.assertFalse(self.tur())
        self.assertEqual(self.satirlar(), [])

    def test_bos_tur_false_imlec_ilerlerse_true(self):
        self.assertFalse(self.tur(), "kayıt yokken durum değişmez")
        self.ekle("s1", "ses_kok", 1000, tip="model-switched")
        self.assertTrue(self.tur(), "adım üretmese de imleç ilerledi")
        self.assertFalse(self.tur(), "ikinci boş çağrıda durum değişmez")

    def test_sorgu_plani_bilesik_indeks_kullanir(self):
        con = sqlite3.connect(self.db)
        con.executescript("""
            CREATE INDEX session_message_time_created_idx ON session_message (time_created);
            CREATE INDEX session_message_session_time_created_id_idx ON session_message (session_id, time_created, id);
        """)
        plan = " ".join(str(r[3]) for r in con.execute("EXPLAIN QUERY PLAN " + istatistik._OC_SORGU, ("ses_kok", 0, 5000)))
        con.close()
        self.assertIn("session_message_session_time_created_id_idx", plan)


class Kanca(Base):
    def stop(self, sid, **kw):
        return hook.handle("claude", self.root, {"hook_event_name": "Stop", "session_id": sid,
                                                 "cwd": str(self.root), **kw}, None, NOW)

    def dokum(self):
        tr = self.tmp / "k.jsonl"
        tr.write_text(_cc("u1", "2026-12-20T10:00:00Z", "claude-opus-5-5", "m1", "medium") + "\n",
                      encoding="utf-8", newline="")
        return str(tr)

    def test_tur_sonu_yazar_ve_kapatilabilir(self):
        tr = self.dokum()
        with mock.patch.dict(os.environ, {"BELLEK_ISTATISTIK": "0"}):
            self.stop("k0", transcript_path=tr)
        self.assertEqual(self.satirlar(), [])
        self.stop("k1", transcript_path=tr)
        self.stop("k1", transcript_path=tr)
        self.assertEqual([(r["m"], r["e"], r["n"]) for r in self.satirlar("adim")], [("claude-opus-5-5", "medium", 1)])

    def test_hata_turu_bozmaz(self):
        with mock.patch.object(istatistik, "tur_sonu", side_effect=RuntimeError("x")):
            out = self.stop("k2", transcript_path=self.dokum())
        self.assertIsInstance(json.loads(out), dict)
        sayac = "\n".join(p.read_text(encoding="utf-8") for p in (self.root / "log").glob("counters*.jsonl"))
        self.assertIn('"where": "istatistik"', sayac)


class Ozet(Claude):
    def test_ozet_ve_komut(self):
        self.tur()
        an = datetime(2026, 12, 21, tzinfo=timezone.utc)
        d = istatistik.ozet(self.root, 30, "hafta", now=an)
        self.assertEqual(d["kapsam"]["adim"], 3)
        self.assertEqual((d["kapsam"]["efor_bilinen"], d["kapsam"]["efor_bilinmiyor"]), (1, 2))
        self.assertEqual(d["gecis"]["neden"], {"kota": 1})
        self.assertEqual(d["red"], [{"havuz": "claude", "pencere": "5s", "adet": 1}])
        self.assertEqual(istatistik.ozet(self.root, 1, now=datetime(2027, 3, 1, tzinfo=timezone.utc))["kapsam"]["adim"],
                         0, "dönem dışı kayıt sayılmaz")
        m = istatistik.metin(d, an)
        self.assertIn("claude-opus-5-5", m)
        self.assertIn("kota", m)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = cli.main(["istatistik", "--vault", str(self.root), "--hepsi", "--json"])
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(buf.getvalue())["kapsam"]["adim"], 3)

    def test_bos_kasa(self):
        self.assertIn("kayıt yok", istatistik.metin(istatistik.ozet(self.root)))


if __name__ == "__main__":
    unittest.main()
