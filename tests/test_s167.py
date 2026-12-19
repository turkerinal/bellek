"""S-167: masaüstü penceresi yok. Onay kodu bütün CLI'larda metinde görünür (model de görür); onay, kullanıcının kodu
KENDİ mesajında yazmasına bağlıdır (hostun kullanıcı mesajı kaydı). Telegram paralel; kendi terminalinde kod sorulur.

Öldürücü: model kodu bilip kullanıcı yazmadan onay geçerse `test_model_kodu_bilse_de_kullanici_yazmadan_calismaz`,
kod doğrulanmadan komut çalışırsa `test_yanlis_kod_calistirmaz`, Telegram yolu bozulursa
`test_telegram_onayi_kodsuz_calistirir` kırmızı.
"""

from __future__ import annotations

import io
import json
import os
import re
import sqlite3
import time
from unittest import mock

from bellek import cli, ekrankod, iste, otonom, yetki
from bellek.hosts import hook

from .helpers import NOW
from .test_iste import Ortam

KOMUT = 'rm -rf "$COZULMEZ/yok-boyle-bir-sey"'  # PIN düzeyi (hedefi belirsiz silme), zararsız
OTURUM = {"claude": "9da9-oturum", "opencode": "ses_s167deneme", "agy": "agy-oturum", "codex": "codex-oturum"}


class Kayitli(Ortam):
    """Her hostun kullanıcı mesajı kaydını sahte dosyalara yönlendirir."""

    def setUp(self):
        super().setUp()
        self.gecmis = {h: self.d / f"{h}-history.jsonl" for h in ("claude", "agy", "codex")}
        self.db = self.d / "opencode.db"
        con = sqlite3.connect(self.db)
        con.execute("create table session_message (id text, session_id text, type text, seq integer, "
                    "time_created integer, time_updated integer, data text)")
        con.commit()
        con.close()
        env = {"BELLEK_CLAUDE_HISTORY": str(self.gecmis["claude"]), "BELLEK_AGY_HISTORY": str(self.gecmis["agy"]),
               "BELLEK_CODEX_HISTORY": str(self.gecmis["codex"]), "BELLEK_OPENCODE_DB": str(self.db)}
        for m in (mock.patch("bellek.uzakonay.etkin", return_value=False), mock.patch.dict(os.environ, env)):
            m.start()
            self.addCleanup(m.stop)

    def yaz(self, host, metin, oturum=None, gecikme=1.0, tur="user"):
        """Kullanıcı (ya da `tur`) mesajını hostun kendi kayıt biçiminde ekler."""
        zaman = time.time() + gecikme
        oturum = OTURUM[host] if oturum is None else oturum
        if host == "opencode":
            con = sqlite3.connect(self.db)
            con.execute("insert into session_message values (?,?,?,?,?,?,?)",
                        ("m", oturum, tur, 1, int(zaman * 1000), 0, json.dumps({"text": metin})))
            con.commit()
            con.close()
            return
        satir = {"claude": {"display": metin, "timestamp": int(zaman * 1000), "sessionId": oturum},
                 "agy": {"display": metin, "timestamp": int(zaman * 1000), "conversationId": oturum},
                 "codex": {"text": metin, "ts": int(zaman), "session_id": oturum}}[host]
        with open(self.gecmis[host], "a", encoding="utf-8") as f:
            f.write(json.dumps(satir) + "\n")

    def pre(self, cmd=KOMUT, host="claude"):
        out = hook.handle(host, self.root, {"hook_event_name": "PreToolUse", "session_id": OTURUM[host],
                                            "cwd": str(self.repo), "tool_name": "Bash",
                                            "tool_input": {"command": cmd}}, None, NOW)
        d = json.loads(out)
        return str(d.get("hookSpecificOutput", {}).get("permissionDecisionReason") or d.get("reason") or "")

    @staticmethod
    def kod(neden):
        m = re.search(r"Approval code: (\d{4})", neden)
        return m.group(1) if m else None

    def calistir(self, kod=None, **kw):
        return iste.calistir([KOMUT], str(self.repo), self.root, "gerekli", NOW, kod=kod, **kw)


class KapiKodu(Kayitli):
    def setUp(self):
        super().setUp()
        otonom.yaz(self.root, "dugme")

    def test_her_cli_ayni_yontem(self):
        for host in ("claude", "opencode", "agy", "codex"):
            with self.subTest(host=host):
                neden = self.pre(host=host)
                kod = self.kod(neden)
                self.assertIsNotNone(kod, neden)
                self.assertIn(f"TYPE the code {kod}", neden)
                self.yaz(host, f"onaylıyorum {kod}")
                self.assertEqual(self.calistir(kod), 0)

    def test_model_kodu_bilse_de_kullanici_yazmadan_calismaz(self):
        for host in ("claude", "opencode", "agy", "codex"):
            with self.subTest(host=host):
                kod = self.kod(self.pre(host=host))
                if host == "opencode":
                    self.yaz(host, f"Onaylamak için {kod} yazın", tur="assistant")  # modelin mesajı sayılmaz
                self.yaz(host, "evet")
                self.yaz(host, kod, oturum="baska-oturum")  # başka oturum sayılmaz
                with mock.patch("subprocess.run") as run, self.assertRaises(iste.IsteError) as e:
                    self.calistir(kod)
                run.assert_not_called()
                self.assertIn("kendi mesajında", str(e.exception))

    def test_kod_verilmeden_onceki_mesaj_sayilmaz(self):
        kod = self.kod(self.pre())
        self.yaz("claude", kod, gecikme=-30)
        with self.assertRaises(iste.IsteError):
            self.calistir(kod)

    def test_kayit_okunamazsa_reddeder(self):
        kod = self.kod(self.pre())
        self.yaz("claude", kod)
        with mock.patch.dict(os.environ, {"BELLEK_CLAUDE_HISTORY": str(self.d / "yok.jsonl")}), \
                self.assertRaises(iste.IsteError):
            self.calistir(kod)

    def test_yanlis_kod_calistirmaz(self):
        kod = self.kod(self.pre())
        yanlis = f"{(int(kod) + 1) % 10000:04d}"
        self.yaz("claude", yanlis)
        with mock.patch("subprocess.run") as run:
            for _ in range(3):
                with self.assertRaises(iste.IsteError):
                    self.calistir(yanlis)
            run.assert_not_called()
        self.yaz("claude", kod)
        with self.assertRaises(iste.IsteError):  # 3 başarısız denemeden sonra doğru kod da geçmez
            self.calistir(kod)

    def test_tek_kullanimlik(self):
        kod = self.kod(self.pre())
        self.yaz("claude", kod)
        self.assertEqual(self.calistir(kod), 0)
        with mock.patch("subprocess.run") as run, mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(self.calistir(kod), 0)  # "zaten yapıldı": tek kullanımlık, komut ikinci kez çalışmaz
        run.assert_not_called()

    def test_kodsuz_cagri_bekler(self):
        self.pre()
        with self.assertRaises(iste.IsteError) as e:
            self.calistir()
        self.assertIn("kodu iste", str(e.exception))

    def test_telegram_onayi_kodsuz_calistirir(self):
        self.pre()
        a = ekrankod.anahtar(str(self.repo), iste._coz([KOMUT])[1])
        self.assertTrue(ekrankod.telegram_onayla(self.root, a))
        self.assertEqual(self.calistir(), 0)

    def test_telegram_kuruluysa_bekleyici_ve_yonerge(self):
        with mock.patch("bellek.uzakonay.etkin", return_value=True), mock.patch("subprocess.Popen") as popen:
            neden = self.pre()
        self.assertIn("--telegram-bekle", popen.call_args.args[0])
        self.assertIn("iste --onay-bekle", neden)
        self.assertIn("in the foreground", neden)
        self.assertIn("visible reply text", neden)
        self.assertIn("or approve on Telegram", neden)

    def test_yonergedeki_komut_birebir_eslesir(self):
        # Canlı hata (2026-12-19): yönerge komutu vermiyordu, ajan sözcüklere bölünce anahtar tutmadı.
        import shlex
        neden = self.pre()
        self.assertIn("-- " + shlex.quote(KOMUT), neden)
        argv = shlex.split(re.search(r"iste --onay-bekle --neden \"[^\"]*\" -- (.+?)` from", neden).group(1))
        self.assertEqual(ekrankod.dogrula(self.root, str(self.repo), iste._coz(argv)[1], None), "bekliyor")

    def test_onay_bekle_telegram_gelince_calistirir(self):
        import threading
        self.pre()
        a = ekrankod.anahtar(str(self.repo), iste._coz([KOMUT])[1])
        threading.Timer(1.5, ekrankod.telegram_onayla, (self.root, a)).start()
        self.assertEqual(self.calistir(bekle=True, bekle_sn=10), 0)

    def test_onay_bekle_sure_dolunca_calistirmaz(self):
        self.pre()
        with mock.patch("subprocess.run") as run, self.assertRaises(iste.IsteBekliyor):
            self.calistir(bekle=True, bekle_sn=1.5)
        run.assert_not_called()

    def test_bekleme_turu_sohbete_yazilan_kodu_gorur_her_cli(self):
        import threading
        for host in ("claude", "opencode", "agy", "codex"):
            with self.subTest(host=host):
                kod = self.kod(self.pre(host=host))
                threading.Timer(1.0, self.yaz, (host, f"tamam {kod}")).start()
                self.assertEqual(self.calistir(bekle=True, bekle_sn=8), 0)

    def test_bekleme_turu_modelin_ya_da_yanlis_kodu_saymaz(self):
        kod = self.kod(self.pre(host="opencode"))
        self.yaz("opencode", f"Onay kodu {kod}", tur="assistant")
        self.yaz("opencode", f"{(int(kod) + 1) % 10000:04d}")
        self.yaz("opencode", kod, oturum="baska")
        with mock.patch("subprocess.run") as run, self.assertRaises(iste.IsteBekliyor):
            self.calistir(bekle=True, bekle_sn=2.5)
        run.assert_not_called()

    def test_tamamlanan_istek_ikinci_cagride_zaten_yapildi_der(self):
        # Canlı gözlem (2026-12-19, Codex ve OpenCode): bekleme kodu yakalayıp komutu çalıştırdı, ajan bir de `--kod`
        # verdi; "bekleyen istek yok, doğrudan çalıştır" yerine "zaten yapıldı" (0) almalı, komut ikinci kez çalışmaz.
        kod = self.kod(self.pre())
        self.yaz("claude", kod)
        self.assertEqual(self.calistir(kod), 0)
        err = io.StringIO()
        with mock.patch("subprocess.run") as run, mock.patch("sys.stderr", err):
            self.assertEqual(self.calistir(kod), 0)
            self.assertEqual(self.calistir(bekle=True, bekle_sn=1), 0)
        run.assert_not_called()
        self.assertIn("zaten onaylandı", err.getvalue())

    def test_yeni_kod_tamamlandi_izini_siler(self):
        kod = self.kod(self.pre())
        self.yaz("claude", kod)
        self.assertEqual(self.calistir(kod), 0)
        yeni = self.kod(self.pre())
        with mock.patch("subprocess.run") as run, self.assertRaises(iste.IsteError):
            self.calistir(kod if kod != yeni else f"{(int(kod) + 1) % 10000:04d}")
        run.assert_not_called()

    def test_kapanan_istekte_bekleme_2_ile_biter(self):
        self.pre()
        a = ekrankod.anahtar(str(self.repo), iste._coz([KOMUT])[1])
        ekrankod.dizin(self.root).joinpath(f"{a}.json").unlink()
        with self.assertRaises(iste.IsteError):
            self.calistir(bekle=True, bekle_sn=1)

    def test_cli_cikis_kodlari(self):
        self.pre()
        argv = ["iste", "--vault", str(self.root), "--onay-bekle", "--neden", "x", "--", KOMUT]
        with mock.patch.object(ekrankod, "BEKLE_TUR", 1.0), mock.patch("os.getcwd", return_value=str(self.repo)), \
                mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(cli.main(argv), 3)
            a = ekrankod.anahtar(str(self.repo), iste._coz([KOMUT])[1])
            ekrankod.telegram_onayla(self.root, a)
            self.assertEqual(cli.main(argv), 0)
            self.assertEqual(cli.main(argv), 0)  # zaten yapıldı: komut ikinci kez çalışmaz

    def test_kaydi_bilinmeyen_hostta_kod_yok(self):
        out = hook.handle("hermes", self.root, {"hook_event_name": "PreToolUse", "session_id": "h",
                                                "cwd": str(self.repo), "tool_name": "Bash",
                                                "tool_input": {"command": KOMUT}}, None, NOW)
        self.assertNotIn("Approval code", out)

    def test_gizli_kanal_kullanilmaz(self):
        out = hook.handle("claude", self.root, {"hook_event_name": "PreToolUse", "session_id": "s",
                                                "cwd": str(self.repo), "tool_name": "Bash",
                                                "tool_input": {"command": KOMUT}}, None, NOW)
        self.assertNotIn("systemMessage", out)

    def test_tek_dokunus_otonomda_kod_istemez(self):
        gercek = iste.hazirla
        with mock.patch.object(iste, "hazirla", side_effect=lambda *a, **k: {**gercek(*a, **k), "duzey": "dugme"}):
            self.assertIsNone(self.kod(self.pre()))

    def test_kaldirilan_secenek_komutun_icine_dokunmaz(self):
        argv, rc = cli._kaldirilan(["iste", "--neden", "x", "--", "grep", "--gun", "1", "dosya"])
        self.assertIsNone(rc)
        self.assertEqual(argv, ["iste", "--neden", "x", "--", "grep", "--gun", "1", "dosya"])

    def test_bash_sonrasi_kanca_kurulmaz_eskisi_sessiz(self):
        from bellek.hosts import install
        blok = install._hooks_block("claude", self.root, True)["PostToolUse"]
        self.assertFalse(any(g["matcher"] == "Bash" for g in blok))
        self.assertEqual(hook.main(["--host", "claude", "--vault", str(self.root), "--yalniz-kod"]), 0)


class KorumaliAlan(Kayitli):
    """S-167 ek 4: agy komutu sandbox'ta çalıştırır; motor kullanıcı kaydını okuyamaz. Kanca (sandbox dışı) teyit eder."""

    def setUp(self):
        super().setUp()
        otonom.yaz(self.root, "dugme")

    def kanca(self, cmd, host="agy"):
        if host == "agy":
            veri = {"hookEventName": "PreToolUse", "conversationId": OTURUM["agy"], "cwd": str(self.repo),
                    "toolCall": {"name": "run_command", "args": {"CommandLine": cmd, "Cwd": str(self.repo)}}}
            return hook.handle("agy", self.root, veri, "PreToolUse", NOW)
        return hook.handle(host, self.root, {"hook_event_name": "PreToolUse", "session_id": OTURUM[host],
                                             "cwd": str(self.repo), "tool_name": "Bash",
                                             "tool_input": {"command": cmd}}, None, NOW)

    def sandbox(self):
        return mock.patch.dict(os.environ, {"BELLEK_AGY_HISTORY": str(self.d / "okunamaz.jsonl"),
                                            "BELLEK_CLAUDE_HISTORY": str(self.d / "okunamaz.jsonl")})

    def test_kanca_teyidiyle_sandboxta_onaylanir(self):
        import shlex
        kod = self.kod(self.pre(host="agy"))
        self.yaz("agy", kod)
        out = self.kanca(f"/kasa/bellek iste --kod {kod} --neden \"x\" -- {shlex.quote(KOMUT)}")
        self.assertNotIn('"deny"', out)
        with self.sandbox():
            self.assertEqual(self.calistir(kod), 0)

    def test_kullanici_yazmadiysa_kanca_isaretlemez(self):
        import shlex
        kod = self.kod(self.pre(host="agy"))
        self.yaz("agy", "evet")
        self.kanca(f"./bellek iste --kod {kod} -- {shlex.quote(KOMUT)}")
        with self.sandbox(), mock.patch("subprocess.run") as run, self.assertRaises(iste.IsteError):
            self.calistir(kod)
        run.assert_not_called()

    def test_yanlis_kod_isaretlemez(self):
        import shlex
        kod = self.kod(self.pre(host="agy"))
        yanlis = f"{(int(kod) + 1) % 10000:04d}"
        self.yaz("agy", yanlis)
        self.kanca(f"./bellek iste --kod {yanlis} -- {shlex.quote(KOMUT)}")
        self.assertIsNone(ekrankod.oku(self.root, ekrankod.anahtar(str(self.repo), iste._coz([KOMUT])[1]))
                          .get("kullanici_teyit"))

    def test_motor_yolu_ortam_degiskeniyle(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": OTURUM["claude"]}):
            with self.assertRaises(yetki.EkranKoduGerekli) as e:
                yetki.ask_consent("bellek — otonom mod", "otonom modu aç", timeout=1, root=self.root,
                                  baglam={"tur": "otonom", "duzey": "pin"})
            kod = re.search(r"Onay kodu: (\d{4})", str(e.exception)).group(1)
            self.yaz("claude", kod)
            self.kanca(f"BELLEK_ONAY_KODU={kod} ./bellek otonom ac", host="claude")
            with self.sandbox(), mock.patch.dict(os.environ, {"BELLEK_ONAY_KODU": kod}):
                self.assertTrue(yetki.ask_consent("bellek — otonom mod", "otonom modu aç", timeout=1, root=self.root,
                                                  baglam={"tur": "otonom", "duzey": "pin"}))


class HostTanima(Ortam):
    def test_ortam_hostu_her_cli(self):
        temiz = {k: "" for k in ("CLAUDECODE", "OPENCODE", "CODEX_THREAD_ID", "CODEX_SANDBOX",
                                 "ANTIGRAVITY_CONVERSATION_ID", "ANTIGRAVITY_AGENT")}
        for env, beklenen in (({"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "c1"}, ("claude", "c1")),
                              ({"OPENCODE": "1"}, ("opencode", "")),
                              ({"CODEX_THREAD_ID": "t1"}, ("codex", "t1")),
                              ({"ANTIGRAVITY_CONVERSATION_ID": "a1"}, ("agy", "a1"))):
            with self.subTest(env=env), mock.patch.dict(os.environ, {**temiz, **env}):
                self.assertEqual(ekrankod.ortam_hostu(), beklenen)
        self.assertEqual(ekrankod.KOD_HOSTLARI, frozenset({"claude", "opencode", "agy", "codex"}))


class Terminal(Ortam):
    def soru(self, girdi):
        with mock.patch("bellek.yetki._human_tty", return_value=True), \
                mock.patch("bellek.uzakonay.etkin", return_value=False), \
                mock.patch("sys.stdin", io.StringIO(girdi)), mock.patch("select.select", return_value=([1], [], [])), \
                mock.patch("sys.stdout", io.StringIO()) as out:
            sonuc = yetki.ask_consent("başlık", "metin\n\nOnaylıyor musunuz?", timeout=5, root=self.root,
                                      baglam={"tur": "iste", "duzey": "pin"})
        return sonuc, out.getvalue()

    def test_terminalde_kod_yazilinca_onay(self):
        with mock.patch("secrets.randbelow", return_value=4821):
            self.assertEqual(self.soru("4821\n")[0], True)
            self.assertEqual(self.soru("evet\n")[0], False)
            sonuc, cikti = self.soru("1234\n")
        self.assertFalse(sonuc)
        self.assertIn("4821", cikti)

    def test_pencere_kodu_yok(self):
        self.assertFalse(hasattr(yetki, "dialog_var"))
        self.assertFalse(hasattr(yetki, "_pencere"))
        with mock.patch("bellek.yetki._human_tty", return_value=False), \
                mock.patch("bellek.uzakonay.etkin", return_value=False), \
                mock.patch.dict(os.environ, {"DISPLAY": ":0"}), mock.patch("subprocess.Popen") as popen:
            with self.assertRaises(yetki.YetkiError):
                yetki.ask_consent("b", "m", timeout=1, root=self.root, baglam={"tur": "iste", "duzey": "pin"})
        popen.assert_not_called()


class MotorKodu(Kayitli):
    """Motorun kendi onayları (yetki, otonom, commit…): aynı yöntem, kod hata iletisinde."""

    def setUp(self):
        super().setUp()
        m = mock.patch.dict(os.environ, {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": OTURUM["claude"]})
        m.start()
        self.addCleanup(m.stop)
        os.environ.pop("BELLEK_ONAY_KODU", None)

    def sor(self, kod=None):
        env = {"BELLEK_ONAY_KODU": kod} if kod else {}
        with mock.patch.dict(os.environ, env):
            return yetki.ask_consent("bellek — otonom mod", "otonom modu aç", timeout=1, root=self.root,
                                     baglam={"tur": "otonom", "duzey": "pin"})

    def ilk_kod(self):
        with self.assertRaises(yetki.EkranKoduGerekli) as e:
            self.sor()
        return re.search(r"Onay kodu: (\d{4})", str(e.exception)).group(1)

    def test_kullanici_yazinca_onaylanir_tek_kullanimlik(self):
        kod = self.ilk_kod()
        self.yaz("claude", kod)
        self.assertTrue(self.sor(kod))
        with self.assertRaises(yetki.EkranKoduGerekli):
            self.sor()

    def test_kullanici_yazmadan_onaylanmaz(self):
        kod = self.ilk_kod()
        with self.assertRaises(yetki.YetkiError) as e:
            self.sor(kod)
        self.assertIn("kendi mesajında", str(e.exception))

    def test_bekleme_turu_motor_yolu(self):
        import threading
        kod = self.ilk_kod()
        threading.Timer(1.0, self.yaz, ("claude", kod)).start()
        with mock.patch.dict(os.environ, {"BELLEK_ONAY_BEKLE": "1"}), mock.patch.object(ekrankod, "BEKLE_TUR", 8.0):
            self.assertTrue(self.sor())

    def test_bekleme_turu_motor_yolu_onaysiz(self):
        self.ilk_kod()
        with mock.patch.dict(os.environ, {"BELLEK_ONAY_BEKLE": "1"}), mock.patch.object(ekrankod, "BEKLE_TUR", 1.0), \
                self.assertRaises(yetki.EkranKoduGerekli) as e:
            self.sor()
        self.assertIn("BELLEK_ONAY_BEKLE=1", str(e.exception))

    def test_telegram_onayi_genel(self):
        self.ilk_kod()
        a = ekrankod.genel_anahtar(os.getcwd(), "bellek — otonom mod", "otonom modu aç")
        self.assertTrue(ekrankod.telegram_onayla(self.root, a))
        self.assertTrue(self.sor())

    def test_insan_onayi_yonergeyi_basar(self):
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            self.assertFalse(cli._insan_onayi(self.root, NOW, "b", "m", {"tur": "otonom", "duzey": "pin"}, "yok", "x"))
        self.assertIn("BELLEK_ONAY_KODU=<the code", err.getvalue())
        self.assertIn("BELLEK_ONAY_BEKLE=1", err.getvalue())
        self.assertRegex(err.getvalue(), r"Onay kodu: \d{4}")

    def test_ajan_dışı_ortamda_kod_yolu_yok(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": ""}), self.assertRaises(yetki.YetkiError) as e:
            self.sor()
        self.assertNotIsInstance(e.exception, yetki.EkranKoduGerekli)
