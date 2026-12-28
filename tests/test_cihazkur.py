"""S-200 tek onaylı cihaz kurulumu: plan, imzalı onay, giriş karar tablosu. Ağ, tarayıcı ve gerçek hesap yok."""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bellek import cihazgiris as G, cihazkur as K, uyduonay, uzakonay

E = "ali@example.com"


def sayfa(url, *ogeler, metin=(), parola=False):
    return {"url": url, "metin": list(metin), "parola": parola, "ogeler": [
        {"tur": "yaz", "ad": "", "dolu": o == "DOLU"} if o in ("BOS", "DOLU") else {"tur": "tikla", "ad": o} for o in ogeler]}


class Karar(unittest.TestCase):
    def k(self, x, s, kod=""):
        return G.karar(x, E, kod, s)

    def test_resmi_akislar(self):
        gg = "https://accounts.google.com/v3/signin/accountchooser?x=1"
        cd = "https://auth.openai.com/codex/device"
        for x, s, kod, bek in (
                ("claude", sayfa("https://claude.ai/login?r=1", "E-posta ile devam et", "Google ile devam et"), "", ("tikla", 1)),
                ("claude", sayfa(gg, "Veli veli@example.com", f"Ali {E}", "Başka bir hesap kullan"), "", ("tikla", 1)),
                ("claude", sayfa("https://claude.ai/oauth/authorize?c=1", "Reddet", "Yetkilendir", metin=[f"{E} olarak giriş yapıldı"]), "", ("tikla", 1)),
                ("claude", sayfa("https://platform.claude.com/oauth/code/callback?code=abc&state=def", "Kopyala"), "", ("kod", "abc#def")),
                ("agy", sayfa("https://accounts.google.com/signin/oauth/id", "Gizlilik", "Oturum açın", metin=[E]), "", ("tikla", 1)),
                ("agy", sayfa("https://antigravity.google/oauth-callback?code=4/x", "Copy to clipboard"), "", ("kod", "4/x")),
                ("codex", sayfa(cd, *["BOS"] * 9), "ABCD-12345", ("yaz", list(enumerate("ABCD12345")))),
                ("codex", sayfa(cd, *["DOLU"] * 9, "Devam et"), "ABCD-12345", ("tikla", 9)),
                ("opencode", sayfa("https://opencode.ai/console/device", "BOS", "Devam Et"), "ABCD-1234", ("yaz", [(0, "ABCD-1234")])),
                ("opencode", sayfa("https://opencode.ai/console/device", "Reddet", "Onayla", metin=["Kod ABCD-1234"]), "ABCD-1234", ("tikla", 1))):
            self.assertEqual(self.k(x, s, kod), bek, s["url"])

    def test_durulan_ekranlar(self):
        for ne, x, s, kod in (
                ("parola alanı", "agy", sayfa("https://accounts.google.com/v3/signin/x", "Sonraki", parola=True), ""),
                ("doğrulama adımı", "agy", sayfa("https://accounts.google.com/v3/signin/challenge/totp", "Sonraki"), ""),
                ("parola adresi", "codex", sayfa("https://auth.openai.com/log-in/password", "Devam et"), ""),
                ("ödeme", "opencode", sayfa("https://auth.opencode.ai/billing", "Devam et"), ""),
                ("hesap listede yok", "claude", sayfa("https://accounts.google.com/v3/signin/accountchooser", "Veli veli@example.com"), ""),
                ("başka hesap", "claude", sayfa("https://claude.ai/oauth/authorize", "Yetkilendir", metin=["veli@example.com"]), ""),
                ("başka cihazın kodu", "opencode", sayfa("https://opencode.ai/console/device", "Onayla", metin=["Kod WXYZ-9999"]), "ABCD-1234"),
                ("tanınmayan form", "claude", sayfa("https://claude.ai/login", "BOS", "Devam et"), ""),
                ("benzer hesap adı", "agy", sayfa("https://accounts.google.com/v3/signin/accountchooser", f"x{E}"), "")):
            self.assertEqual(self.k(x, s, kod)[0], "dur", ne)

    def test_yabanci_sayfaya_dokunulmaz(self):
        for u in ("http://claude.ai/oauth/a", "https://claude.ai/settings", "https://claude.ai.evil.com/oauth/", "https://x@claude.ai/oauth/",
                  "https://claude.ai/oauth/%2e%2e/settings", "https://claude.ai:444/oauth/a", "https://mail.google.com/", "about:blank",
                  "https://auth.openai.com/codex/device"):
            self.assertEqual(self.k("claude", sayfa(u, "Devam et", "Yetkilendir")), ("bekle",), u)

    def test_yeni_yetki_isteyen_dugmeye_basilmaz(self):
        self.assertEqual(self.k("agy", sayfa("https://accounts.google.com/signin/oauth/consent", "İzin ver", "Allow", metin=[E])), ("bekle",))

    def test_cikti_cozumu(self):
        u = "https://auth.openai.com/codex/device"
        self.assertEqual(G.cikti_coz("codex", f"\x1b[1m1. Aç\x1b[0m\r\n  \x1b[94m{u}\x1b[0m\r\n2. kod\r\n   \x1b[94mABCD-12345\x1b[0m\r\n"), (u, "ABCD-12345"))
        self.assertEqual(G.cikti_coz("claude", "https://claude.ai/oauth/author"), ("", ""))  # yarım satır beklenir
        self.assertEqual(G.cikti_coz("claude", "https://kotu.example/oauth/ \n"), ("", ""))


class EkranVar(unittest.TestCase):
    def test_onceden_acik_sayfa_yok_sayilir(self):
        u = "https://platform.claude.com/oauth/code/callback?code=ESKI&state=S"
        e = G.Ekran.__new__(G.Ekran)
        e.eski, e._belgeler = set(), lambda: [(":1.1", "/7", u, 1)]
        e.onceki_sayfalari_yoksay()
        self.assertIsNone(e.oku("claude"))

    def test_bot_oturumunda_ekran_kullanici_yoneticisinden_ogrenilir(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            for cikti, bek in (("PATH=/x\nWAYLAND_DISPLAY=wayland-0\n", True), ("DISPLAY=:0\n", True), ("PATH=/x\nDISPLAY=\n", False)):
                with mock.patch.object(G.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, cikti, "")):
                    self.assertEqual(G._ekran_var(), bek)


class Akis(unittest.TestCase):
    """Sahte giriş komutu + sahte sayfalar: kod yalnız bekleyen komuta gider."""
    KOMUT = "print('https://claude.ai/oauth/authorize?a=1 ', flush=True)\nimport sys\nsys.exit(0 if sys.stdin.readline().strip() == 'K#S' else 1)"

    def calis(self, sayfalar, bekle=0.0):
        class Sahte:
            tik = []

            def oku(self, x):
                return sayfalar[0] if len(sayfalar) == 1 else sayfalar.pop(0)

            def tikla(self, x, s, n):
                self.tik.append(s["ogeler"][n]["ad"])
        p = subprocess.Popen([sys.executable, "-c", self.KOMUT], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        t, acilan = [0.0], []
        try:
            G.yurut("claude", E, _Satir(p), Sahte(), acilan.append, saat=lambda: t[0] + time.monotonic() * 0,
                    uyu=lambda s: (t.__setitem__(0, t[0] + s), time.sleep(.01)))
        finally:
            p.kill()
            p.wait()
            p.stdin.close()
            p.stdout.close()
        return Sahte.tik, acilan

    def test_bastan_sona(self):
        tik, acilan = self.calis([sayfa("https://claude.ai/login", "Google ile devam et"),
                                  sayfa("https://accounts.google.com/v3/signin/accountchooser", E),
                                  sayfa("https://claude.ai/oauth/authorize", "Yetkilendir", metin=[E]),
                                  sayfa("https://platform.claude.com/oauth/code/callback?code=K&state=S")])
        self.assertEqual((tik, len(acilan)), (["Google ile devam et", E, "Yetkilendir"], 1))

    def test_parola_cikarsa_birakir(self):
        with self.assertRaisesRegex(G.GirisError, "parola"):
            self.calis([sayfa("https://accounts.google.com/v3/signin/challenge/pwd", parola=True)])

    def test_sayfa_gelmezse_birakir(self):
        with self.assertRaisesRegex(G.GirisError, "gelmedi"):
            self.calis([sayfa("https://haber.example/")])

    def test_ayni_ekranda_donmez(self):
        with self.assertRaisesRegex(G.GirisError, "ilerlenemedi"):
            self.calis([sayfa("https://claude.ai/login", "Google ile devam et")])


class _Satir:
    """Uçbirim `\\r`yi satır sonuna çevirir; boruda bunu test yapar."""

    def __init__(self, p):
        self.p, self.stdout, self.wait, self.stdin = p, p.stdout, p.wait, self

    def write(self, b):
        self.p.stdin.write(b.replace(b"\r", b"\n"))

    def flush(self):
        self.p.stdin.flush()


KESIF = {"sistem": "Linux", "makine": "x86_64", "python": [3, 13, 5], "ev": "/srv/a", "dagitim": "Debian", "ad": "d", "root": False,
         "disk_gb": 90, "ram_gb": 8, "ekran": False, "nvidia": False, "kasa": False, "kasa_dolu": False, "motor": "", "cihaz": {}, "kutu": {},
         "is": {}, "kutu_cron": False, "giris": dict.fromkeys(K.KLI, False),
         "arac": {**dict.fromkeys(("git", "curl", "tar", "apt-get", "dpkg-deb", "ssh-keygen", "systemctl", "crontab"), True), **dict.fromkeys(K.KLI, False)}}


class Kasa(unittest.TestCase):
    """Kasa anahtarı yalnız kasa deposuna eklenir ve ikinci koşuda yinelenmez."""

    def test_anahtar_bir_kez_ve_yalniz_kasaya(self):
        acik, cagri, betik, kayitli = "ssh-ed25519 " + "A" * 68, [], [], []

        class S:
            def calis(self, b, *a, **k):
                betik.append(b)
                return acik + " x\n"

        def gh(a, **k):
            cagri.append(a[1:])
            if a[2] == "deploy-key":
                kayitli.append(k["input"].strip())
            return subprocess.CompletedProcess(a, 0, "\n".join(kayitli) if a[2].endswith("/keys") else "ssh-ed25519 HOST\n", "")
        k = K.Kurulum(Path("/x"), S(), dict(KESIF), hedef="a@b", ad="yeni", kimlik="k", kapsam={}, hesaplar={}, kasa_uzak="https://github.com/u/kasa.git")
        with mock.patch.object(K.subprocess, "run", gh):
            k.calis("kasa")
            k.calis("kasa")
        ekle = [c for c in cagri if c[1] == "deploy-key"]
        self.assertEqual(ekle, [["repo", "deploy-key", "add", "-", "--repo", "u/kasa", "--title", "bellek yeni", "--allow-write"]])
        self.assertIn("git@github.com:u/kasa.git", betik[-1])
        self.assertNotIn("core.sshCommand", "".join(betik))  # senkron bu ayarı reddeder


@unittest.skipUnless(shutil.which("ssh-keygen") and os.name == "posix", "ssh-keygen ve POSIX gerekir")
class Plan(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp(prefix="kur-"))
        self.addCleanup(shutil.rmtree, self.d, True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("XDG_")}
        for p in (mock.patch.dict(os.environ, {**env, "HOME": str(self.d), "USERPROFILE": str(self.d)}, clear=True), mock.patch.object(uzakonay, "_ev", lambda: self.d)):
            p.start()
            self.addCleanup(p.stop)

    def plan(self, hesap=None, engel="", **ek):
        a, atla = K.plan(self.d / "kasa", {**KESIF, **ek}, hesap or {}, engel)
        return [x for x, _ in a], atla

    def test_bos_cihaz(self):
        a, atla = self.plan(dict.fromkeys(K.KLI, E), arac={**KESIF["arac"], "git": False})
        self.assertEqual(a, ["git", "kasa", "bellek", "cli:claude", "cli:codex", "cli:opencode", "cli:agy", "ortam",
                             "giris:claude", "giris:codex", "giris:opencode", "giris:agy", "esles", "servis", "dogrula"])

    def test_kurulu_olan_yeniden_kurulmaz(self):
        a, atla = self.plan(kasa=True, giris=dict.fromkeys(K.KLI, True), arac=dict.fromkeys(KESIF["arac"], True))
        self.assertEqual(a, ["bellek", "ortam", "esles", "servis", "dogrula"])

    def test_projeler_ve_anahtarlari_listede(self):
        pr = {"gizli": {"depo": "u/gizli", "dal": "main", "acik": False}, "acik": {"depo": "u/acik", "dal": "main", "acik": True}}
        m = dict(K.plan(self.d / "kasa", dict(KESIF), {}, "", pr)[0])
        self.assertIn("yeni anahtar", m["proje:gizli"])
        self.assertNotIn("yeni anahtar", m["proje:acik"])
        self.assertLess(list(m).index("proje:gizli"), list(m).index("esles"))
        iz = K.proje_izinleri(pr, "/srv/a")
        self.assertEqual(iz["gizli"], {"yol": "/srv/a/bellek-projects/gizli", "uzak": "git@github.com-gizli:u/gizli.git", "dal": "main", "gonder": True})
        self.assertFalse(iz["acik"]["gonder"])
        kurulu = {**KESIF, "kutu": {"projeler": iz}}
        self.assertNotIn("proje:gizli", dict(K.plan(self.d / "kasa", kurulu, {}, "", pr)[0]))
        self.assertEqual(K.mevcut_izin(kurulu, "c-0", iz)["projeler"], [])
        genis = {**KESIF, "kutu": {"projeler": {"gizli": {**iz["gizli"], "birlestir": True}}}}
        self.assertEqual(K.mevcut_izin(genis, "c-0", iz)["projeler"], ["gizli"])

    def test_eksik_arac_yonetici_yetkisi_olmadan_kurulur(self):
        self.assertIn("arac", self.plan(arac={**KESIF["arac"], "rg": False, "node": True})[0])
        self.assertNotIn("arac", self.plan(arac={**KESIF["arac"], "rg": True})[0])

    def test_yarida_kalan_kurulum_komut_izni_degisti_diye_yeniden_sormaz(self):
        k = lambda s: K.mevcut_izin({**KESIF, "is": {"seviye": s}}, "c-0", {}, "serbest")  # noqa: E731
        self.assertEqual(k("kapali"), k("serbest"))

    def test_komut_gonderenleri_onay_kapsaminda(self):
        def mevcut(*ids):
            return K.mevcut_izin({"is": {"gonderenler": list(ids)}}, "c-0", {}, "serbest")
        self.assertEqual(mevcut(), mevcut("c-0"))
        self.assertNotEqual(mevcut(), mevcut("c-1"))
        kap = self.kapsam(mevcut=mevcut("c-1"), is_izin="serbest")
        m = K.onay_metni("a@b", 22, "x", KESIF, uyduonay.anahtar_olustur(), False, [], [], kap, "u")
        self.assertIn("c-1", m)
        self.assertIn("otomatik", m)

    def test_sure_dolunca_yeni_adim_baslamaz(self):
        saat = [1000]
        adimlar = []

        def calis(a):
            adimlar.append(a)
            saat[0] += K.ONAY_OMRU_SN

        with mock.patch.object(K, "Ssh") as ssh, mock.patch.object(K, "host_anahtari", return_value=(uyduonay.anahtar_olustur(), True)), \
                mock.patch.object(K.cihaz, "kimlik", return_value={"tanitildi": True, "misafir": False, "id": "c-0"}), \
                mock.patch.object(K.esleme, "anahtarlari_tazele"), mock.patch.object(K.Kurulum, "calis", side_effect=calis), \
                mock.patch.object(K.time, "time", lambda: saat[0]):
            ssh.return_value.calis.return_value = json.dumps({**KESIF, "cihaz": {}})
            r = K.kur(self.d, "a@b", "x", kimlik="test", kasa_uzak="u", onay=lambda m: True, yaz=lambda s: None)
            self.assertEqual(adimlar, ["kasa"])
            self.assertFalse(r["tamam"])
            self.assertIn("süresi", r["adimlar"][-1]["neden"])

    def test_proje_hatasinda_eslesme_yapilmaz(self):
        pr = {"p": {"depo": "u/p", "dal": "main", "acik": True}}
        adimlar = []

        def calis(a):
            adimlar.append(a)
            if a == "proje:p":
                raise K.KurError("klon başarısız")

        with mock.patch.object(K, "Ssh") as ssh, mock.patch.object(K, "host_anahtari", return_value=(uyduonay.anahtar_olustur(), True)), \
                mock.patch.object(K.cihaz, "kimlik", return_value={"tanitildi": True, "misafir": False, "id": "c-0"}), \
                mock.patch.object(K.esleme, "anahtarlari_tazele"), mock.patch.object(K.Kurulum, "calis", side_effect=calis):
            ssh.return_value.calis.return_value = json.dumps({**KESIF, "cihaz": {}})
            def kur(onay):
                return K.kur(self.d, "a@b", "x", kimlik="test", projeler=pr, kasa_uzak="u", onay=onay, yaz=lambda s: None)
            self.assertFalse(kur(lambda m: True)["tamam"])
            self.assertNotIn("esles", adimlar)
            self.assertFalse(kur(None)["tamam"])
            self.assertEqual(adimlar.count("proje:p"), 2)

    def test_farkta_yalniz_eksik_olan_gorunur(self):
        from bellek import yetenek
        o = lambda s: {"motor": "1", "arac": {}, "giris": {}, "is": s, "tam": ["c-0"], "ajanlar": list(K.KLI)}  # noqa: E731
        self.assertEqual(yetenek.fark(o("kapali"), o("serbest"), "c-0"), [])
        self.assertEqual(len(yetenek.fark(o("serbest"), o("kapali"), "c-0")), 1)

    def test_ana_cihazin_kutusu_yoksa_acilir(self):
        from bellek import gece, kutu
        with mock.patch.object(gece, "systemd_user_dir", lambda: self.d), mock.patch.object(kutu, "servis_kur") as s:
            K.ana_kutusu(self.d)
            s.assert_called_once_with(self.d)
            (self.d / kutu.SERVIS_ADI).touch()
            K.ana_kutusu(self.d)
            self.assertEqual(s.call_count, 1)

    def test_atlanan_nedeniyle_yazilir(self):
        a, atla = self.plan(dict.fromkeys(K.KLI, E), "ana cihazın ekranı kilitli")
        self.assertFalse([x for x in a if x.startswith("giris")])
        self.assertIn("claude girişi: ana cihazın ekranı kilitli", atla)

    def test_kurulamayan_cihaz(self):
        for ek in ({"root": True}, {"python": [3, 9, 2]}, {"sistem": "Darwin"}, {"kasa_dolu": True}, {"disk_gb": 1},
                   {"arac": {**KESIF["arac"], "curl": False}}, {"arac": {**KESIF["arac"], "git": False, "apt-get": False}}):
            with self.assertRaises(K.KurError, msg=str(ek)):
                self.plan(**ek)

    def test_sir_ve_yerel_program_tasinmaz(self):
        (self.d / ".claude.json").write_text(json.dumps({"mcpServers": {
            "uzak": {"type": "http", "url": "https://m.example/mcp"}, "yerel": {"command": "/srv/a/x", "env": {"T": "s"}},
            "ic": {"type": "http", "url": "http://127.0.0.1:8000/mcp"}, "basli": {"url": "https://m.example/a", "headers": {"Authorization": "s"}},
            "adreste": {"url": "https://m.example/a?token=s"}}}), encoding="utf-8", newline="\n")
        self.assertEqual(K.tasinan_mcp()["claude"], {"uzak": {"type": "http", "url": "https://m.example/mcp"}})
        self.assertEqual(K._yerel_mcp(), ["adreste", "basli", "ic", "yerel"])
        (self.d / ".claude").mkdir()
        (self.d / ".claude" / "settings.json").write_text(json.dumps({"model": "m", "permissions": {"allow": ["*"]}, "env": {"K": "s"}, "hooks": {}}), encoding="utf-8", newline="\n")
        self.assertEqual(K.tercihler()["claude"], {"model": "m"})

    def kapsam(self, **ek):
        return {"hedef": "a@b", "port": 22, "ad": "x", "host": "h", "ajanlar": ["claude"], "is_izin": None, "mevcut": {}, "kasa": "u", "hesaplar": {},
                "adimlar": ["kasa", "bellek", "esles"], **ek}

    def test_onay_kaldigi_yerden_surer_ama_buyumez(self):
        uyduonay.anahtar_olustur()
        o = K.onay_yaz(self.kapsam())
        self.assertTrue(K.onay_gecerli(o, self.kapsam()))
        self.assertTrue(K.onay_gecerli(o, self.kapsam(adimlar=["esles"])))
        for ek in ({"adimlar": ["kasa", "giris:claude"]}, {"ajanlar": ["claude", "codex"]}, {"host": "baska"}, {"is_izin": "serbest"},
                   {"hedef": "a@c"}, {"mevcut": {"projeler": ["p"]}}):
            self.assertFalse(K.onay_gecerli(o, self.kapsam(**ek)), ek)
        with mock.patch.object(K.time, "time", lambda: time.monotonic() * 0 + 9e9):
            self.assertFalse(K.onay_gecerli(o, self.kapsam()))

    def test_ajanin_yazdigi_onay_gecmez(self):
        uyduonay.anahtar_olustur()
        o = K.onay_yaz(self.kapsam())
        for s in (None, {}, {"govde": o["govde"].replace("claude", "codex"), "imza": o["imza"]}, {"govde": o["govde"], "imza": ""}):
            self.assertFalse(K.onay_gecerli(s, self.kapsam()))

    def test_onay_metni_her_seyi_gosterir(self):
        k = {**KESIF, "kutu": {"esler": {"c-1": {"is_al": True}}, "projeler": {"p": {}}}}
        a, atla = K.plan(self.d / "kasa", k, {"claude": E}, "")
        kap = self.kapsam(mevcut=K.mevcut_izin(k, "c-0"))
        host = uyduonay.anahtar_olustur()
        m = K.onay_metni("a@b", 22, "x", k, host, False, a, atla, kap, "u")
        for s in (uyduonay.parmak_izi(host), "İLK KEZ", "a@b", "c-1", "izinli projeler: p", *(b for _, b in a), *atla):
            self.assertIn(s, m)
        self.assertNotIn(E, m)
        self.assertNotIn("TAM YETKİ", m)
        t = K.onay_metni("a@b", 22, "x", k, host, False, a, atla, {**kap, "tam": True, "onay": True, "is_izin": "serbest", "ajanlar": list(K.KLI)}, "u")
        for s in ("TAM YETKİ", "claude, codex, opencode, agy", "Telegram", "serbest"):
            self.assertIn(s, t)

    def test_kur_pin_duzeyidir(self):
        from bellek.commands import devices
        self.assertTrue("cihaz kur a@b --ad x".startswith(devices._CIHAZ_PIN))


if __name__ == "__main__":
    unittest.main()
