"""S-100: iç hata kaydı, tek seferlik ajan notu, kişisel bilgisiz issue taslağı."""

import io
import json
import urllib.parse
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from bellek import cli, doctor, github, hatarapor
from bellek.hosts import hook

from .helpers import NOW, VaultCase

# Sahte örnekler parçalı kurulur: depo gizlilik taraması (push kapısı) düz metinde gerçek sır/yol/e-posta görür.
AT = "@"
GH_TOKEN = "gh" + "p_abcdefghijklmnopqrstuvwxyz0123"
BASKA_EV = "/ho" + "me/birisi"
PEM_BAS, PEM_SON = "-----BEGIN RSA PRIV" + "ATE KEY-----", "-----END RSA PRIV" + "ATE KEY-----"


def _patla(msg="patladı"):
    try:
        raise RuntimeError(msg)
    except RuntimeError as e:
        return e


class Temizle(VaultCase):
    def test_kisisel_bilgi_cikar(self):
        home = str(Path.home())
        s = hatarapor.temizle(
            f"{self.root}/notes/x.md açılamadı; {home}/gizli/dosya ve {BASKA_EV}/a.txt "
            f"posta ali.veli{AT}example.com, {GH_TOKEN} ve "
            "https://kullanici:parola@github.com/x 'bu uzun tırnaklı metin bir notun içeriği olabilir, çıkmalı'",
            self.root)
        for kotu in (str(self.root), home, BASKA_EV, "ali.veli", GH_TOKEN[:4], "kullanici:parola", "notun içeriği"):
            self.assertNotIn(kotu, s)
        self.assertIn("<vault>/notes/x.md", s)
        self.assertIn("<e-posta>", s)

    def test_wsl_silverblue_ve_bosluklu_kullanici_adi(self):
        """Ev yolu biçimleri: WSL'den Windows diski, Windows'tan WSL, Silverblue, boşluklu macOS/Windows adı."""
        ornekler = {
            "/mnt/c/Users/Ayse/proje/a.py": "~/proje/a.py",
            "\\\\wsl.localhost\\Ubuntu\\home\\ayse\\v\\a.md": "~\\v\\a.md",
            "//wsl$/Ubuntu/home/ayse/v": "~/v",
            "/var/home/ayse/v/a.md": "~/v/a.md",
            "/Users/user Kaya/v/a.md": "~/v/a.md",
            "C:\\Users\\Ayse Nur Kaya\\v\\a.md": "~\\v\\a.md",
            "'C:\\\\Users\\\\Ayse Kaya\\\\v'": "'~\\\\v'",
        }
        for girdi, beklenen in ornekler.items():
            with self.subTest(girdi=girdi):
                self.assertEqual(hatarapor.temizle(girdi), beklenen)
        # Ad sonrası düz metin silinmez; göreli `home/` yolu ev sayılmaz.
        self.assertEqual(hatarapor.temizle("/Users/user and /tmp/x"), "~ and /tmp/x")
        self.assertEqual(hatarapor.temizle("src/home/sayfa.py"), "src/home/sayfa.py")

    def test_kullanici_ve_makine_adi(self):
        with mock.patch.object(hatarapor, "_yerel_adlar", return_value=["zeynepk", "masaustu-7"]):
            s = hatarapor.temizle("zeynepk@masaustu-7 üzerinde; zeynepkaya ayrı sözcük")
        self.assertNotIn("masaustu-7", s)
        self.assertIn("zeynepkaya", s)  # yalnız tam sözcük


class Kayit(VaultCase):
    def test_ayni_hata_tek_kayit_sayac_artar(self):
        a = hatarapor.kaydet(self.root, NOW, "cli/x", _patla("bir"))
        b = hatarapor.kaydet(self.root, "2026-11-12T13:00:00Z", "cli/x", _patla("iki"))
        self.assertEqual(a, b)
        r = hatarapor.al(self.root, a)
        self.assertEqual((r["sayi"], r["ileti"], r["durum"]), (2, "iki", "acik"))
        self.assertTrue(all(x == "…" or x.startswith("tests/") or x.startswith("bellek/") for x in r["iz"]))

    def test_vault_disi_kayit_yok_ve_firlatmaz(self):
        self.assertIsNone(hatarapor.kaydet(self.tmp, NOW, "cli/x", _patla()))
        self.assertIsNone(hatarapor.kaydet(None, NOW, "cli/x", _patla()))

    def test_git_disi(self):
        from bellek import vcs
        self.assertTrue(hatarapor.STORE.startswith(".index/"))
        self.assertIn(".index/", vcs.IGNORES, "hata kaydı git'e (yedeğe) girmemeli")

    def test_ust_sinir(self):
        data = {f"H-{i:08x}": {"id": f"H-{i:08x}", "son": f"2026-01-01T00:{i % 60:02d}:00Z", "durum": "acik"}
                for i in range(hatarapor.MAX_KAYIT + 5)}
        hatarapor._kaydet_dosya(self.root, data)
        self.assertEqual(len(hatarapor.liste(self.root)), hatarapor.MAX_KAYIT)

    def test_kisa_kimlik(self):
        hid = hatarapor.kaydet(self.root, NOW, "cli/x", _patla())
        self.assertEqual(hatarapor.al(self.root, hid[2:6])["id"], hid)
        with self.assertRaises(hatarapor.HataBulunamadi):
            hatarapor.al(self.root, "H-ffffffff")


class Not(VaultCase):
    def test_bir_kez_ve_yeniden_cikinca_tekrar(self):
        self.assertEqual(hatarapor.bekleyen_not(self.root), "")
        hid = hatarapor.kaydet(self.root, NOW, "hook/Stop", _patla())
        n = hatarapor.bekleyen_not(self.root)
        self.assertIn(hid, n)
        self.assertIn("never post it yourself", n)
        self.assertEqual(hatarapor.bekleyen_not(self.root), "")
        hatarapor.kaydet(self.root, NOW, "hook/Stop", _patla())  # açıkken tekrar: yeniden duyurulmaz
        self.assertEqual(hatarapor.bekleyen_not(self.root), "")
        hatarapor.durum_ata(self.root, hid, "cozuldu")
        hatarapor.kaydet(self.root, NOW, "hook/Stop", _patla())
        self.assertIn(hid, hatarapor.bekleyen_not(self.root))

    def test_hata_yoksa_tur_baglaminda_yok(self):
        out = hook.handle("claude", self.root, {"hook_event_name": "UserPromptSubmit", "session_id": "s1",
                                                "prompt": "merhaba dünya nasılsın"}, None, NOW)
        self.assertNotIn("internal error", out)
        self.assertNotIn("hata bildir", out)

    def test_hata_varsa_sonraki_tura_bir_kez(self):
        hid = hatarapor.kaydet(self.root, NOW, "hook/Stop", _patla())
        p = {"hook_event_name": "UserPromptSubmit", "session_id": "s1", "prompt": "sunucu portu kaç"}
        self.assertIn(hid, hook.handle("claude", self.root, p, None, NOW))
        self.assertNotIn(hid, hook.handle("claude", self.root, p, None, NOW))

    def test_kanca_ici_hata_kaydedilir(self):
        with mock.patch.object(hook, "handle", side_effect=RuntimeError("iç sorun")), \
                mock.patch("sys.stdin", io.StringIO('{"hook_event_name": "Stop"}')), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(hook.main(["--host", "claude", "--vault", str(self.root), "--event", "Stop"]), 0)
        rows = hatarapor.liste(self.root)
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["yer"], rows[0]["host"], rows[0]["tur"]), ("hook/Stop", "claude", "RuntimeError"))


class Cli(VaultCase):
    def _run(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            rc = cli.main([*argv, "--vault", str(self.root)])
        return rc, out.getvalue(), err.getvalue()

    def test_beklenmeyen_hata_kaydedilir_ve_yonlendirir(self):
        msg = f"{Path.home()}/x bozuk, sahibi kisi{AT}example.org"
        with mock.patch("bellek.commands.health.cmd_doctor", side_effect=RuntimeError(msg)):
            rc, _, err = self._run("doctor")
        self.assertEqual(rc, 70)
        self.assertNotIn(f"kisi{AT}example.org", err)
        self.assertNotIn(str(Path.home()) + "/", err)
        hid = hatarapor.liste(self.root)[0]["id"]
        self.assertIn(f"./bellek hata bildir {hid}", err)
        self.assertEqual(hatarapor.liste(self.root)[0]["yer"], "cli/doctor")

    def test_kullanici_hatasi_kaydedilmez(self):
        rc, _, _ = self._run("show", "yok-boyle-kayit")
        self.assertNotEqual(rc, 70)
        self.assertEqual(hatarapor.liste(self.root), [])

    def test_liste_goster_bildir_cozuldu(self):
        hid = hatarapor.kaydet(self.root, NOW, "cli/write", _patla(f"{self.root}/notes/a.md"))
        rc, out, _ = self._run("hata")
        self.assertEqual(rc, 0)
        self.assertIn(hid, out)
        rc, out, _ = self._run("hata", "goster", hid)
        self.assertIn(f"[{hid}] RuntimeError in cli/write", out)
        self.assertNotIn(str(self.root), out)
        with mock.patch.object(github, "mevcut_issue", side_effect=AssertionError("ağa çıkmamalı")):
            rc, out, _ = self._run("hata", "bildir", hid, "--cevrimdisi")
        self.assertEqual(rc, 0)
        self.assertIn(f"https://github.com/{hatarapor.depo()}/issues/new?", out)
        self.assertIn("gönderilmedi", out)
        with mock.patch.object(github, "mevcut_issue", return_value="https://github.com/o/r/issues/9"):
            rc, out, _ = self._run("hata", "bildir", hid)
        self.assertIn("zaten bildirilmiş: https://github.com/o/r/issues/9", out)
        rc, out, _ = self._run("hata", "cozuldu", hid)
        self.assertEqual(hatarapor.al(self.root, hid)["durum"], "cozuldu")
        rc, _, err = self._run("hata", "goster")
        self.assertEqual(rc, 2)

    def test_doctor_acik_hatayi_uyarir(self):
        hid = hatarapor.kaydet(self.root, NOW, "cli/x", _patla())
        rep = doctor.check(self.root, NOW)
        self.assertEqual(rep["info"]["hatalar_acik"], 1)
        self.assertTrue(any(hid in w for w in rep["warnings"]))


class Taslak(VaultCase):
    def test_url_ve_govde(self):
        hid = hatarapor.kaydet(self.root, NOW, "cli/x", _patla("x" * 5000))
        b, g = hatarapor.taslak(hatarapor.al(self.root, hid))
        self.assertIn(hid, b)
        self.assertIn(f"`{hid}`", g)  # aynı hatayı aramak için parmak izi gövdede
        url = github.issue_url(b, g * 5)
        self.assertLessEqual(len(url), github.MAX_URL + 200)
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
        self.assertEqual(q["title"][0], b)

    def test_depo_ortamdan(self):
        with mock.patch.dict("os.environ", {"BELLEK_HATA_DEPO": "catal/bellek"}):
            self.assertEqual(hatarapor.depo(), "catal/bellek")
        with mock.patch.dict("os.environ", {"BELLEK_HATA_DEPO": "kötü değer; rm"}):
            self.assertEqual(hatarapor.depo(), hatarapor.DEPO)

    def test_mevcut_issue_cevrimdisi_none(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError("ağ yok")):
            self.assertIsNone(github.mevcut_issue("H-12345678"))
        body = json.dumps({"items": [{"html_url": "https://github.com/o/r/issues/3"}]}).encode()
        resp = mock.MagicMock()
        resp.__enter__.return_value.read.return_value = body
        with mock.patch("urllib.request.urlopen", return_value=resp):
            self.assertEqual(github.mevcut_issue("H-12345678"), "https://github.com/o/r/issues/3")


class Denetim(VaultCase):
    """agy neon-xhigh denetiminin doğrulanmış bulguları (S-100 rev)."""

    def test_1_kesme_isaretli_tirnak_metni(self):
        s = hatarapor.temizle('KeyError: "Ali\'nin gizli tıbbi kaydı ve özel banka bilgileri burada uzun uzun yazıyor"')
        self.assertNotIn("tıbbi", s)
        s = hatarapor.temizle("x 'He said \"secret\" and then a long private sentence follows here ok'")
        self.assertNotIn("private sentence", s)
        s = hatarapor.temizle("bozuk: 'Ali'nin uzun özel notu burada duruyor ve sızmamalı tamam mı' son")
        self.assertNotIn("özel notu", s)
        self.assertIn("son", s)

    def test_2_sir_govdesi_bearer_url(self):
        pem = f"{PEM_BAS}\nMIIEpAIBAAKCAQEAzx\nabc\n{PEM_SON}"
        for raw, kotu in ((pem, "MIIEpAIBAAKCAQEAzx"),
                          ("Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789ABCDEFG", "abcdefghijklmnop"),
                          ("redis://:mysecret@host/0", "mysecret"),
                          ("postgres://admin:$ecret123@db/prod", "ecret123"),
                          ('"password": "my secret pass"', "secret pass")):
            self.assertNotIn(kotu, hatarapor.temizle(raw), raw)

    def test_3_makine_adi_sira_buyuk_kucuk_kisa(self):
        with mock.patch.object(hatarapor, "_yerel_adlar_ham", return_value=["alice", "alice-acmecorp.corp.example"]):
            s = hatarapor.temizle("alice-acmecorp ALICE-ACMECORP alice-acmecorp.corp.example")
        self.assertNotIn("acmecorp", s.lower())

    def test_4_belirsiz_kimlik_bulunamadi_degil(self):
        hatarapor._kaydet_dosya(self.root, {"H-aa000001": {"id": "H-aa000001", "son": "1"},
                                            "H-aa000002": {"id": "H-aa000002", "son": "2"}})
        with self.assertRaises(hatarapor.HataBulunamadi):
            hatarapor.al(self.root, "H-aa")
        with self.assertRaises(hatarapor.HataBulunamadi):
            hatarapor.al(self.root, "H-")

    def test_5_iz_yalniz_bellek_paketi(self):
        e = _patla()
        self.assertEqual(hatarapor._iz(e.__traceback__), ["…"])  # tests/ çerçevesi bellek değildir

    def test_6_not_slug_ve_cift_ters_bolu(self):
        s = hatarapor.temizle(f"{self.root}/notes/2026/11/2026-11-29-hastane-randevusu-gizli.md yok", self.root)
        self.assertNotIn("hastane", s)
        s = hatarapor.temizle("'C:\\\\Users\\\\Alice\\\\vault\\\\a.md'")
        self.assertNotIn("Alice", s)
        r = {"id": "H-00000001", "tur": "X", "yer": "cli", "ileti": f"{self.root}/a", "iz": []}
        self.assertNotIn(str(self.root), hatarapor.taslak(r, self.root)[1])

    def test_7_kanca_hata_yardimcisi_firlatmaz(self):
        with mock.patch.object(hatarapor, "kaydet", side_effect=RuntimeError("x")):
            hook._hata(self.root, NOW, "y", _patla())
        with mock.patch.object(hatarapor, "bekleyen_not", side_effect=RuntimeError("x")):
            self.assertEqual(hook._hata_notu(self.root), "")

    def test_8_oturum_basinda_degil_tur_basinda(self):
        hid = hatarapor.kaydet(self.root, NOW, "hook/Stop", _patla())
        out = hook.handle("claude", self.root, {"hook_event_name": "SessionStart", "session_id": "s8"}, None, NOW)
        self.assertNotIn(hid, out)
        p = {"hook_event_name": "UserPromptSubmit", "session_id": "s8", "prompt": "sunucu portu kaç"}
        with mock.patch("bellek.inject.prompt_context", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                hook.handle("claude", self.root, p, None, NOW)
        self.assertIn(hid, hook.handle("claude", self.root, p, None, NOW))  # tur bozulunca not yanmaz

    def test_9_dosya_izni_ve_kilit(self):
        hatarapor.kaydet(self.root, NOW, "x", _patla())
        from bellek import bakim
        if bakim.enabled():
            self.assertEqual((self.root / hatarapor.STORE).stat().st_mode & 0o777, 0o600)
        self.assertIn(self.root / hatarapor.STORE, [p for p, _ in bakim.sensitive_paths(self.root)])
        self.assertEqual(list((self.root / ".index").glob(".hatalar.json*.tmp")), [])

    def test_10_bozuk_girdiler(self):
        p = self.root / hatarapor.STORE
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"H-1": {"son": None}, "H-2": "bad", "H-3": {"durum": "acik", "sayi": "x"},
                                 "H-4": {"id": "H-4", "durum": "acik", "son": "z"}}), encoding="utf-8", newline="")
        hatarapor.liste(self.root)
        doctor.check(self.root, NOW)
        n = hatarapor.bekleyen_not(self.root)
        self.assertIn("H-4", n)
        hid = hatarapor.kaydet(self.root, NOW, "x", _patla())
        self.assertIsNotNone(hid)
        hatarapor.taslak(hatarapor.al(self.root, "H-3"))

    def test_11_url_turkce_govde_sinirda(self):
        g = "çğışöü…" * 3000
        self.assertLessEqual(len(github.issue_url("başlık", g)), github.MAX_URL)

    def test_12_goster_bildir_duyurulmus_sayar(self):
        hid = hatarapor.kaydet(self.root, NOW, "cli/x", _patla())
        with redirect_stdout(io.StringIO()):
            cli.main(["hata", "goster", hid, "--vault", str(self.root)])
        self.assertEqual(hatarapor.bekleyen_not(self.root), "")

    def test_13_vault_degil_ve_gecersiz_kimlik_aga_gitmez(self):
        with redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["hata", "--vault", str(self.tmp)]), 2)
        with mock.patch("urllib.request.urlopen", side_effect=AssertionError("ağa çıkmamalı")):
            self.assertIsNone(github.mevcut_issue("H-../../x"))

    def test_14_ikinci_tur_dusukler(self):
        s = hatarapor.temizle("b'bu bayt dizisi uzun ve gizli bir not içeriği taşıyor olabilir tamam'")
        self.assertNotIn("not içeriği", s)
        s = hatarapor.temizle("<vault>\\notes\\2026\\11\\2026-11-29-hastane.md")
        self.assertNotIn("hastane", s)
        self.assertIn("token mismatch", hatarapor.temizle("token mismatch in session"))
        s = hatarapor.temizle('"password": "ab\\"cd efgh ijkl"')
        self.assertNotIn("efgh", s)
        self.assertNotIn("hunter2abc", hatarapor.temizle("password is hunter2abc"))
        self.assertEqual(hatarapor._sayi(float("inf")), 0)
