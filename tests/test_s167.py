"""S-167: masaüstü penceresi yok; onay ekran kodu (Claude Code), kendi terminali ya da Telegram ile. İlk gelen kazanır.

Öldürücü: kod modele giden metne sızarsa `test_kod_yalniz_kullaniciya`, kod doğrulanmadan komut çalışırsa
`test_yanlis_kod_calistirmaz`, Telegram onayı yolu bozulursa `test_telegram_onayi_kodsuz_calistirir` kırmızı.
"""

from __future__ import annotations

import io
import json
import os
import re
from unittest import mock

from bellek import ekrankod, iste, otonom, yetki
from bellek.hosts import hook

from .helpers import NOW
from .test_iste import Ortam

from bellek import cli

KOMUT = 'rm -rf "$COZULMEZ/yok-boyle-bir-sey"'  # PIN düzeyi (hedefi belirsiz silme), zararsız


class EkranKodu(Ortam):
    def setUp(self):
        super().setUp()
        otonom.yaz(self.root, "dugme")
        m = mock.patch("bellek.uzakonay.etkin", return_value=False)
        m.start()
        self.addCleanup(m.stop)

    def pre(self, cmd, host="claude"):
        out = hook.handle(host, self.root, {"hook_event_name": "PreToolUse", "session_id": "s167", "cwd": str(self.repo),
                                            "tool_name": "Bash", "tool_input": {"command": cmd}}, None, NOW)
        return json.loads(out) if out else {}

    def kod(self, out):
        m = re.search(r"onay kodu: (\d{4})", out.get("systemMessage", ""))
        return m.group(1) if m else None

    def test_kod_yalniz_kullaniciya(self):
        out = self.pre(KOMUT)
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        kod = self.kod(out)
        self.assertIsNotNone(kod, out)
        neden = out["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertNotIn(kod, neden)
        self.assertIn("iste --kod <CODE>", neden)
        self.assertNotIn(kod, json.dumps(ekrankod.oku(self.root, ekrankod.anahtar(str(self.repo), iste._coz([KOMUT])[1]))))

    def test_dogru_kod_calistirir_tek_kullanimlik(self):
        kod = self.kod(self.pre(KOMUT))
        self.assertEqual(iste.calistir([KOMUT], str(self.repo), self.root, "gerekli", NOW, kod=kod), 0)
        with self.assertRaises(iste.IsteError):  # tüketildi
            iste.calistir([KOMUT], str(self.repo), self.root, "gerekli", NOW, kod=kod)

    def test_yanlis_kod_calistirmaz(self):
        kod = self.kod(self.pre(KOMUT))
        yanlis = f"{(int(kod) + 1) % 10000:04d}"
        with mock.patch("subprocess.run") as run:
            for _ in range(3):
                with self.assertRaises(iste.IsteError):
                    iste.calistir([KOMUT], str(self.repo), self.root, "gerekli", NOW, kod=yanlis)
            run.assert_not_called()
        with self.assertRaises(iste.IsteError):  # 3 yanlıştan sonra doğru kod da geçmez
            iste.calistir([KOMUT], str(self.repo), self.root, "gerekli", NOW, kod=kod)

    def test_kodsuz_cagri_bekler(self):
        self.pre(KOMUT)
        with self.assertRaises(iste.IsteError) as e:
            iste.calistir([KOMUT], str(self.repo), self.root, "gerekli", NOW)
        self.assertIn("kodu iste", str(e.exception))

    def test_telegram_onayi_kodsuz_calistirir(self):
        self.pre(KOMUT)
        a = ekrankod.anahtar(str(self.repo), iste._coz([KOMUT])[1])
        self.assertTrue(ekrankod.telegram_onayla(self.root, a))
        self.assertEqual(iste.calistir([KOMUT], str(self.repo), self.root, "gerekli", NOW), 0)

    def test_telegram_kuruluysa_bekleyici_baslar(self):
        with mock.patch("bellek.uzakonay.etkin", return_value=True), mock.patch("subprocess.Popen") as popen:
            out = self.pre(KOMUT)
        self.assertIn("Telegram", out["systemMessage"])
        argv = popen.call_args.args[0]
        self.assertIn("--telegram-bekle", argv)

    def test_yonergedeki_komut_birebir_eslesir(self):
        # Canlı hata (2026-12-19): yönerge komutu vermiyordu, ajan sözcüklere bölünce anahtar tutmadı.
        import shlex
        neden = self.pre(KOMUT)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("-- " + shlex.quote(KOMUT), neden)
        argv = shlex.split(re.search(r"iste --kod <CODE> --neden \"[^\"]*\" -- (.+?)`", neden).group(1))
        self.assertEqual(ekrankod.dogrula(self.root, str(self.repo), iste._coz(argv)[1], None), "bekliyor")

    def test_onay_bekle_telegram_gelince_calistirir(self):
        import threading
        self.pre(KOMUT)
        a = ekrankod.anahtar(str(self.repo), iste._coz([KOMUT])[1])
        threading.Timer(1.5, ekrankod.telegram_onayla, (self.root, a)).start()
        self.assertEqual(iste.calistir([KOMUT], str(self.repo), self.root, "gerekli", NOW, bekle=True, bekle_sn=10), 0)

    def test_onay_bekle_sure_dolunca_calistirmaz(self):
        self.pre(KOMUT)
        with mock.patch("subprocess.run") as run, self.assertRaises(iste.IsteError):
            iste.calistir([KOMUT], str(self.repo), self.root, "gerekli", NOW, bekle=True, bekle_sn=1.5)
        run.assert_not_called()

    def test_telegram_varsa_yonerge_arka_plan_bekleyisini_soyler(self):
        with mock.patch("bellek.uzakonay.etkin", return_value=True), mock.patch("subprocess.Popen"):
            neden = self.pre(KOMUT)["hookSpecificOutput"]["permissionDecisionReason"]
        self.assertIn("iste --onay-bekle", neden)
        self.assertIn("background", neden)

    def test_kaldirilan_secenek_komutun_icine_dokunmaz(self):
        argv, rc = cli._kaldirilan(["iste", "--neden", "x", "--", "grep", "--gun", "1", "dosya"])
        self.assertIsNone(rc)
        self.assertEqual(argv, ["iste", "--neden", "x", "--", "grep", "--gun", "1", "dosya"])

    def test_gizli_kanali_olmayan_hostta_kod_yok(self):
        for host in ("codex", "agy"):
            out = self.pre(KOMUT, host=host)
            self.assertNotIn("systemMessage", out, host)
            self.assertNotIn("onay kodu", json.dumps(out, ensure_ascii=False))

    def test_tek_dokunus_otonomda_kod_istemez(self):
        gercek = iste.hazirla
        with mock.patch.object(iste, "hazirla", side_effect=lambda *a, **k: {**gercek(*a, **k), "duzey": "dugme"}):
            out = self.pre(KOMUT)
        self.assertNotIn("onay kodu", out.get("systemMessage", ""))

    def test_kod_dosyasi_kabuktan_okunmaz(self):
        out = self.pre("cat .locks/onay-kod/*.json")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
        out = self.pre("grep hook_system_message ~/.claude/projects/x/y.jsonl")
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")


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


class GenelKod(Ortam):
    """Motorun kendi onayları (yetki, otonom, commit…): kod PostToolUse ile yalnız kullanıcıya gider."""

    def setUp(self):
        super().setUp()
        for m in (mock.patch("bellek.uzakonay.etkin", return_value=False),
                  mock.patch.dict(os.environ, {"CLAUDECODE": "1"})):
            m.start()
            self.addCleanup(m.stop)
        os.environ.pop("BELLEK_ONAY_KODU", None)

    def sor(self):
        return yetki.ask_consent("bellek — otonom mod", "otonom modu aç", timeout=1, root=self.root,
                                 baglam={"tur": "otonom", "duzey": "pin"})

    def post(self, host="claude"):
        """Kurulan kanca komutu gibi: launcher üzerinden, ayrı süreçte (hafif yol)."""
        import subprocess
        import sys
        from pathlib import Path
        launcher = Path(__file__).resolve().parents[1] / "bin" / "bellek"
        r = subprocess.run([sys.executable, str(launcher), "hook", "--host", host, "--vault", str(self.root),
                            "--yalniz-kod"], input='{"hook_event_name": "PostToolUse", "tool_name": "Bash"}',
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout) if r.stdout.strip() else {}

    def test_kurulan_kanca_komutu(self):
        from bellek.hosts import install
        blok = install._hooks_block("claude", self.root, True)["PostToolUse"]
        self.assertTrue(any(g["matcher"] == "Bash" and g["hooks"][0]["command"].endswith("--yalniz-kod") for g in blok))
        self.assertTrue(install._ours(blok[-1]["hooks"][0]["command"]))
        self.assertFalse(any(g["matcher"] == "Bash" for g in install._hooks_block("codex", self.root, True)["PostToolUse"]))

    def test_kod_ajana_degil_kullaniciya(self):
        with self.assertRaises(yetki.EkranKoduGerekli) as e:
            self.sor()
        out = self.post()
        kod = re.search(r"onay kodu: (\d{4})", out["systemMessage"]).group(1)
        self.assertNotIn(kod, str(e.exception))
        self.assertNotIn(kod, json.dumps(out.get("hookSpecificOutput", {})))
        self.assertNotIn("systemMessage", self.post())  # bir kez gösterilir, düz kod dosyadan silinir
        self.assertNotIn(kod, "".join(p.read_text(encoding="utf-8") for p in ekrankod.dizin(self.root).glob("*.json")))
        with mock.patch.dict(os.environ, {"BELLEK_ONAY_KODU": kod}):
            self.assertTrue(self.sor())
        with self.assertRaises(yetki.EkranKoduGerekli):  # tek kullanımlık: yeni kod gerekir
            self.sor()

    def test_yanlis_kod_onaylamaz(self):
        with self.assertRaises(yetki.EkranKoduGerekli):
            self.sor()
        kod = re.search(r"onay kodu: (\d{4})", self.post()["systemMessage"]).group(1)
        with mock.patch.dict(os.environ, {"BELLEK_ONAY_KODU": f"{(int(kod) + 1) % 10000:04d}"}):
            for _ in range(3):
                with self.assertRaises(yetki.YetkiError):
                    self.sor()
        with mock.patch.dict(os.environ, {"BELLEK_ONAY_KODU": kod}), self.assertRaises(yetki.YetkiError):
            self.sor()  # 3 yanlıştan sonra iptal; aynı kod yeni bir istek açar, onaylamaz

    def test_baska_hostta_kod_gosterilmez(self):
        with self.assertRaises(yetki.EkranKoduGerekli):
            self.sor()
        self.assertNotIn("systemMessage", self.post("codex"))

    def test_telegram_onayi_genel(self):
        with self.assertRaises(yetki.EkranKoduGerekli):
            self.sor()
        a = ekrankod.genel_anahtar(os.getcwd(), "bellek — otonom mod", "otonom modu aç")
        self.assertTrue(ekrankod.telegram_onayla(self.root, a))
        self.assertTrue(self.sor())

    def test_insan_onayi_yonergeyi_basar(self):
        err = io.StringIO()
        with mock.patch("sys.stderr", err):
            self.assertFalse(cli._insan_onayi(self.root, NOW, "b", "m", {"tur": "otonom", "duzey": "pin"}, "yok", "x"))
        self.assertIn("BELLEK_ONAY_KODU=<kod>", err.getvalue())


class OpenCodeKodu(Ortam):
    """S-167 ek: OpenCode'da kod modelde de görünür; onay, kodun kullanıcının KENDİ mesajında geçmesine bağlı."""
    OTURUM = "ses_s167deneme"

    def setUp(self):
        super().setUp()
        import sqlite3
        self.db = self.d / "opencode.db"
        con = sqlite3.connect(self.db)
        con.execute("create table session_message (id text, session_id text, type text, seq integer, "
                    "time_created integer, time_updated integer, data text)")
        con.commit()
        con.close()
        for m in (mock.patch("bellek.uzakonay.etkin", return_value=False),
                  mock.patch.dict(os.environ, {"BELLEK_OPENCODE_DB": str(self.db)})):
            m.start()
            self.addCleanup(m.stop)

    def mesaj(self, tur, metin, oturum=None, gecikme=1.0):
        import sqlite3
        import time
        con = sqlite3.connect(self.db)
        con.execute("insert into session_message values (?,?,?,?,?,?,?)",
                    ("m", oturum or self.OTURUM, tur, 1, int((time.time() + gecikme) * 1000), 0,
                     json.dumps({"text": metin})))
        con.commit()
        con.close()

    def pre(self, cmd=KOMUT):
        out = hook.handle("opencode", self.root, {"hook_event_name": "PreToolUse", "session_id": self.OTURUM,
                                                  "cwd": str(self.repo), "tool_name": "bash",
                                                  "tool_input": {"command": cmd}}, None, NOW)
        d = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(d["permissionDecision"], "deny")
        return d["permissionDecisionReason"]

    def kod(self, neden):
        return re.search(r"Approval code: (\d{4})", neden).group(1)

    def calistir(self, kod):
        return iste.calistir([KOMUT], str(self.repo), self.root, "gerekli", NOW, kod=kod)

    def test_kullanici_yazinca_onaylanir(self):
        kod = self.kod(self.pre())
        self.mesaj("user", f"onaylıyorum {kod}")
        self.assertEqual(self.calistir(kod), 0)

    def test_model_kodu_bilse_de_kullanici_yazmadan_calismaz(self):
        kod = self.kod(self.pre())
        self.mesaj("assistant", f"Onaylamak için {kod} yazın")  # modelin kendi mesajı sayılmaz
        self.mesaj("user", "evet")
        self.mesaj("user", kod, oturum="ses_baska")  # başka oturum sayılmaz
        with mock.patch("subprocess.run") as run, self.assertRaises(iste.IsteError) as e:
            self.calistir(kod)
        run.assert_not_called()
        self.assertIn("kendi mesajında", str(e.exception))

    def test_kod_verilmeden_onceki_mesaj_sayilmaz(self):
        kod = self.kod(self.pre())
        self.mesaj("user", kod, gecikme=-30)
        with self.assertRaises(iste.IsteError):
            self.calistir(kod)

    def test_db_yoksa_reddeder(self):
        kod = self.kod(self.pre())
        with mock.patch.dict(os.environ, {"BELLEK_OPENCODE_DB": str(self.d / "yok.db")}), \
                self.assertRaises(iste.IsteError):
            self.calistir(kod)

    def test_uc_basarisiz_deneme_iptal(self):
        kod = self.kod(self.pre())
        for _ in range(3):
            with self.assertRaises(iste.IsteError):
                self.calistir(kod)  # kullanıcı yazmadı
        self.mesaj("user", kod)
        with self.assertRaises(iste.IsteError):
            self.calistir(kod)  # istek iptal edildi

    def test_yonerge_kodu_ve_kullanicinin_yazmasini_soyler(self):
        neden = self.pre()
        kod = self.kod(neden)
        self.assertIn(f"iste --kod {kod}", neden)
        self.assertIn("TYPE the code", neden)

    def test_oturumsuz_opencode_cagrisi_kod_uretmez(self):
        out = hook.handle("opencode", self.root, {"hook_event_name": "PreToolUse", "session_id": "anon",
                                                  "cwd": str(self.repo), "tool_name": "bash",
                                                  "tool_input": {"command": KOMUT}}, None, NOW)
        self.assertNotIn("Approval code", out)
