"""S-208: kademe tablosu, öneri, değişiklik, geri alma ve iş anında çözüm. Döküm sabittir; CLI, ağ ve model yoktur."""

import json
import os
import shutil
import time
from pathlib import Path
from unittest import mock

from bellek.hosts import devir, devir_is, hook, model_secim as S, model_tara as T, zamanla, zamanla_kosu

from .helpers import VaultCase, fake_cli
from .test_devir import FAKE

NOW = "2026-12-29T10:00:00Z"
E5 = ["low", "medium", "high", "xhigh", "max"]
RESET = 1799000000  # NOW'dan sonra


def gun(n: int, saat: str = "10:00:00") -> str:
    return time.strftime("%Y-%m-%dT", time.gmtime(S._epoch(NOW) - n * 86400)) + saat + "Z"


def m(cli, model, cikti, tarih, *, kimlik=None, havuz=None, eforlar=E5, **ek):
    ek.setdefault("abonelik", cli != "opencode")
    kimlik = kimlik or model.rpartition("/")[2]
    return T._model(cli, model, kimlik, ek.pop("ad", kimlik), havuz or {"claude": "claude", "codex": "openai"}.get(cli, "opencode-go"),
                    eforlar=eforlar, fiyat=(cikti / 5, cikti) if cikti else None, tarih=tarih, **ek)


def dokum(**degis):
    a = {
        "claude": [m("claude", "opus", 20, "2026-12-21", kimlik="claude-opus-5-6", takma=True),
                   m("claude", "fable", 40, "2026-11-09", kimlik="claude-fable-5-2", takma=True),
                   m("claude", "sonnet", 10, "2026-12-21", kimlik="claude-sonnet-5-6", takma=True),
                   m("claude", "haiku", 0.5, "2026-10-07", kimlik="claude-haiku-5-5", takma=True),
                   m("claude", "claude-sonnet-5-5", 10, "2026-09-28", takma=False),
                   m("claude", "claude-sonnet-5", 10, "2026-06-29", takma=False)],
        "codex": [m("codex", "gpt-6.3-astra", 40, "2026-12-11"), m("codex", "gpt-6.2-sol", 10, "2026-11-17"),
                  m("codex", "gpt-6.1-terra", 5, "2026-10-26"), m("codex", "gpt-6-luna", 0.5, "2026-09-22"),
                  m("codex", "gpt-5.5", 30, "2026-04-23"), m("codex", "gpt-5.6-sol", 30, "2026-07-09")],
        "agy": [m("agy", f"gemini-4-carbon-{e}", 20, "2026-11-10", kimlik="gemini-4-carbon", havuz="agy-gemini", eforlar=[],
                  efor_sabit=e) for e in ("high", "low", "medium")],
        "opencode": [m("opencode", "opencode-go/deepseek-v4.1-flash", 0.6, "2026-12-14", abonelik=True, eforlar=["low", "high"]),
                     m("opencode", "opencode-go/glm-5.4", 4.4, "2026-12-03", abonelik=True),
                     m("opencode", "opencode-go/kimi-k3.1-pro", 10, "2026-10-23", abonelik=True),
                     m("opencode", "opencode-go/kimi-k3.1-pro-fast", 14, "2026-12-20", abonelik=True),
                     m("opencode", "openrouter/x-pro", 12, "2026-12-01", havuz="openrouter", abonelik=False)],
    }
    a.update(degis)
    return {"surum": 1, "zaman": NOW, "fiyat_hatasi": "",
            "araclar": {k: v if isinstance(v, dict) else {"durum": "hazir", "surum": "1", "modeller": v, "kota": []}
                        for k, v in a.items()}}


class Taban(VaultCase):
    def setUp(self):
        super().setUp()
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        for ad in ("claude", "opencode", "agy", "codex"):
            fake_cli(self.bin, ad, "", FAKE)
        temiz = {k: v for k, v in os.environ.items() if k not in {a for grup in S._API_AYARLARI.values() for a in grup}
                 and not k.startswith(("CLAUDE", "OPENCODE", "BELLEK_DEVIR", "CODEX"))}
        e = mock.patch.dict(os.environ, {**temiz, "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                                         "XDG_STATE_HOME": str(self.tmp / "st"), "XDG_CONFIG_HOME": str(self.tmp / "cf"),
                                         "FAKE_LOG": str(self.tmp / "fake.jsonl"), "BELLEK_DEVRET_DURUM": str(self.tmp / "dv"),
                                         "CODEX_HOME": str(self.tmp / "cx"),
                                         "GIT_CONFIG_GLOBAL": os.devnull}, clear=True)
        e.start()
        self.addCleanup(e.stop)
        # Test sahte aracı silince makinede kurulu gerçeği (~/.local/bin, /usr/bin) onun yerine geçmesin.
        ara = shutil.which
        w = mock.patch("shutil.which", lambda ad, *a, **k: ara(ad, path=str(self.bin)) if ad in T.CLILER else ara(ad, *a, **k))
        w.start()
        self.addCleanup(w.stop)
        self.kur(dokum())

    def kur(self, d):
        T.yaz("envanter", d)

    def gunluk(self, *satirlar):
        p = Path(self.root) / "log" / "istatistik.jsonl"
        p.parent.mkdir(exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.writelines(json.dumps(s) + "\n" for s in satirlar)

    def kota(self, havuz, y, *gunler, pen="7g", s=RESET):
        self.gunluk(*({"ts": gun(g), "t": "kota", "h": "x", "p": havuz, "pen": pen, "y": y, "s": s} for g in gunler))

    def oneri(self, kademe):
        return next((o for o in S.oneriler(self.root, NOW) if o["kademe"] == kademe), None)

    def tablo(self, **k):
        with S._kilit():
            S._degistir(k, "test", NOW)

    def cagrilar(self):
        p = self.tmp / "fake.jsonl"
        return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()] if p.exists() else []


class Kademe(Taban):
    def test_sinirlar(self):
        self.assertEqual([S.kademe_bul({"cikti": c}) for c in (0.5, 3, 3.1, 15, 15.1, None, 0)],
                         ["hafif", "hafif", "orta", "orta", "guclu", None, None])

    def test_ref(self):
        self.assertEqual(S.ref_coz("opencode:openrouter/x:free#high"), ("opencode", "openrouter/x:free", "high"))
        for kotu in ("haiku", "claude:", "claude:a b", "claude:a,b", "claude:a#cok", "baska:x", "claude:-p"):
            with self.assertRaises(S.SecimHatasi):
                S.ref_coz(kotu)

    def test_efor_yoksa_en_yakin_dusuk(self):
        self.assertEqual([S._efor(["low", "high"], "medium"), S._efor(["high", "max"], "low"), S._efor([], "low")],
                         ["low", "high", None])


class Kurulum(Taban):
    def test_ilk_oneri(self):
        o = {x["kademe"]: x["yeni"] for x in S.oneriler(self.root, NOW)}
        self.assertEqual(o["hafif"], ["claude:haiku#medium", "codex:gpt-6-luna#medium", "opencode:opencode-go/deepseek-v4.1-flash#low"])
        # Ortada bandın en iyisi: sonnet, sol, kimi. Çeşit (`-fast`) ve token başına ödenen sağlayıcı önerilmez.
        self.assertEqual(o["orta"], ["claude:sonnet#medium", "codex:gpt-6.2-sol#medium", "opencode:opencode-go/kimi-k3.1-pro#medium"])
        # Güçlüde güçlülerin en ucuzu, düşük eforla; eski gpt-5.5 ve aşılmış gpt-5.6-sol öne geçmez.
        self.assertEqual(o["guclu"], ["claude:opus#low", "agy:gemini-4-carbon-low", "codex:gpt-6.3-astra#low"])
        self.assertEqual(S.ayar()["kademeler"], {})  # öneri tabloyu değiştirmez

    def test_kullanilan_ucretli_model_onerilmez(self):
        self.gunluk({"ts": gun(3), "t": "adim", "p": "claude", "m": "x-pro", "n": 1})
        self.assertNotIn("opencode:openrouter/x-pro#medium", self.oneri("orta")["yeni"])  # aynı ad, başka hesap
        self.gunluk({"ts": gun(3), "t": "adim", "p": "openrouter", "m": "x-pro", "n": 1})
        self.assertNotIn("opencode:openrouter/x-pro#medium", self.oneri("orta")["yeni"])

    def test_sik_dolan_havuz_sona(self):
        self.kota("claude", 0.9, 1, 3, 5)
        self.assertEqual(self.oneri("orta")["yeni"][-1], "claude:sonnet#medium")

    def test_modele_ozel_pencere_yalniz_o_modeli_etkiler(self):
        self.kota("claude", 0.9, 1, 3, 5, pen="7g-opus")
        self.assertEqual(self.oneri("orta")["yeni"][0], "claude:sonnet#medium")
        self.assertEqual(self.oneri("guclu")["yeni"][-1], "claude:opus#low")

    def test_tarama_yoksa_oneri_yok(self):
        self.kur({})
        self.assertEqual(S.oneriler(self.root, NOW), [])


class Oneri(Taban):
    def test_kurulu_tablo_sebepsiz_degismez(self):
        S.onayla(self.root, ["hepsi"], NOW)
        self.assertEqual(S.oneriler(self.root, NOW), [])
        S.sec("hafif", "gpt-6-luna", NOW)  # kullanıcının sırası öneriyle geri çevrilmez
        self.assertIsNone(self.oneri("hafif"))

    def test_yeni_surum(self):
        self.tablo(orta=["claude:claude-sonnet-5-5#high", "codex:gpt-6.2-sol#medium"])
        o = self.oneri("orta")
        self.assertEqual(o["yeni"], ["claude:sonnet#high", "codex:gpt-6.2-sol#medium"])  # efor ve yedek korunur
        self.assertIn("claude-sonnet-5-6 çıktı", o["metin"])

    def test_daha_pahali_yeni_surum_onerilmez(self):
        d = dokum()
        d["araclar"]["codex"]["modeller"].append(m("codex", "gpt-7-sol", 14, "2026-12-28"))
        self.kur(d)
        self.tablo(orta=["codex:gpt-6.2-sol", "claude:sonnet"])
        self.assertIsNone(self.oneri("orta"))

    def test_kalkan_model_ve_kaldirilan_arac(self):
        self.tablo(orta=["codex:gpt-6-eski#high", "claude:sonnet#medium"], hafif=["agy:gemini-x-low", "claude:haiku", "codex:gpt-6-luna"])
        self.assertEqual(self.oneri("orta")["yeni"], ["codex:gpt-6.2-sol#high", "claude:sonnet#medium"])
        self.kur(dokum(agy={"durum": "yok", "modeller": [], "kota": []}))
        o = self.oneri("hafif")
        self.assertEqual(o["yeni"], ["claude:haiku", "codex:gpt-6-luna"])
        self.assertIn("kurulu değil", o["metin"])

    def test_gecici_ariza_ve_dusen_giris_tabloyu_bozmaz(self):
        self.tablo(orta=["codex:gpt-6-eski", "claude:sonnet"])
        for durum in ("hata", "giris"):
            self.kur(dokum(codex={"durum": durum, "modeller": [], "kota": []}))
            self.assertIsNone(self.oneri("orta"))

    def test_sik_dolan_kota_yedegi_one_alir(self):
        self.tablo(orta=["claude:sonnet#medium", "codex:gpt-6.2-sol#medium"])
        self.kota("claude", 0.85, 1, 2)
        self.assertIsNone(self.oneri("orta"))  # iki gün: henüz sık değil
        self.kota("claude", 0.85, 4, 40)
        o = self.oneri("orta")
        self.assertEqual(o["yeni"], ["codex:gpt-6.2-sol#medium", "claude:sonnet#medium"])
        self.assertIn("14 günün 3 gününde", o["metin"])
        self.kota("openai", 0.9, 1, 2, 3)  # yedek de doluyorsa yer değiştirmenin yararı yok
        self.assertIsNone(self.oneri("orta"))

    def test_yedeksiz_zincire_yedek(self):
        self.tablo(hafif=["claude:haiku#medium"])
        self.assertEqual(self.oneri("hafif")["yeni"], ["claude:haiku#medium", "codex:gpt-6-luna#medium"])

    def test_ayni_model_iki_halka_olmaz_ve_zincir_uzamaz(self):
        self.tablo(orta=["claude:claude-sonnet-5#high", "claude:claude-sonnet-5-5#low", "codex:gpt-6.2-sol"])
        self.assertEqual(self.oneri("orta")["yeni"], ["claude:sonnet#high", "codex:gpt-6.2-sol"])
        self.tablo(orta=["claude:sonnet#high", "claude:sonnet#low", "codex:gpt-6.2-sol"])
        self.assertIsNone(self.oneri("orta"))  # kullanıcının bilerek yazdığı sıra
        self.tablo(orta=["claude:sonnet", "claude:opus", "claude:fable", "claude:haiku"])
        o = self.oneri("orta")
        self.assertEqual(o["yeni"], ["claude:sonnet", "claude:opus", "claude:fable", "codex:gpt-6.2-sol#medium"])

    def test_gorunmeyen_ve_ust_kademedeki_model(self):
        d = dokum()
        d["araclar"]["claude"]["modeller"].append({**m("claude", "claude-sonnet-5-7", 9, "2026-12-28"), "kayip": True})
        d["araclar"]["opencode"]["modeller"].append(m("opencode", "opencode-go/kimi-k3.1", 2.5, "2026-10-23", abonelik=True))
        self.kur(d)
        self.tablo(orta=["claude:sonnet", "codex:gpt-6.2-sol"])
        self.assertIsNone(self.oneri("orta"))  # son taramada görünmeyen model yeni sürüm sayılmaz
        self.tablo(orta=[])
        self.assertIn("opencode:opencode-go/kimi-k3.1-pro#medium", self.oneri("orta")["yeni"])  # ucuz `kimi-k3.1` onu gizlemez

    def test_oneriler_durulur(self):
        """Rastgele döküm, kota ve tablolarda: önerileri uygulamak en çok iki turda biter (öneri döngüsü yok)."""
        import random
        zar = random.Random(208)
        for _ in range(300):
            d = dokum()
            for a in d["araclar"].values():
                a["modeller"] = [x for x in a["modeller"] if zar.random() < 0.7]
                a["durum"] = zar.choice(["hazir", "hazir", "hazir", "hata", "giris", "yok"])
            refler = [S._ref(x, "medium") for x in S._modeller(dokum())]
            a = {"kademeler": {k: zar.sample(refler, zar.randint(0, 4)) for k in S.KADEMELER}, "gecmis": [], "red": {}}
            satir = [{"ts": gun(g), "t": "kota", "p": h, "pen": "7g", "y": 0.9, "s": RESET}
                     for h in ("claude", "openai", "opencode-go", "agy-gemini") if zar.random() < 0.4 for g in (1, 2, 3)]
            for _ in range(3):
                o = S.oneriler(None, NOW, a=a, env=d, satirlar=satir)
                a["kademeler"].update({x["kademe"]: x["yeni"] for x in o})
            self.assertEqual(o, [], a)


class Degisiklik(Taban):
    def test_onay_ret_geri(self):
        o = self.oneri("hafif")
        S.onayla(self.root, [o["id"]], NOW)
        self.assertEqual(S.ayar()["kademeler"], {"hafif": o["yeni"]})
        orta = self.oneri("orta")["id"]
        S.reddet(self.root, [orta], NOW)
        self.assertIsNone(self.oneri("orta"))
        with self.assertRaises(S.SecimHatasi):
            S.onayla(self.root, [orta], NOW)
        S.sec("hafif", "gpt-6-luna#high", NOW)
        self.assertEqual(S.ayar()["kademeler"]["hafif"][:2], ["codex:gpt-6-luna#high", "claude:haiku#medium"])
        self.assertEqual(len(S.ayar()["kademeler"]["hafif"]), 3)  # aynı modelin eski satırı yinelenmez
        S.geri(NOW)
        self.assertEqual(S.ayar()["kademeler"], {"hafif": o["yeni"]})
        S.geri(NOW)
        self.assertEqual(S.ayar()["kademeler"], {})
        with self.assertRaises(S.SecimHatasi):
            S.geri(NOW)
        self.assertIsNone(self.oneri("orta"))  # geri almak reddi unutturmaz

    def test_birden_cok_kimlik_ya_hep_ya_hic(self):
        a, b = self.oneri("hafif")["id"], self.oneri("orta")["id"]
        with self.assertRaisesRegex(S.SecimHatasi, "yok-1"):
            S.onayla(self.root, [a, "yok-1"], NOW)
        self.assertFalse(S.kuruldu())
        self.assertEqual(len(S.onayla(self.root, [a, b], NOW)), 2)
        self.assertEqual(set(S.ayar()["kademeler"]), {"hafif", "orta"})
        S.geri(NOW)
        self.assertFalse(S.kuruldu())

    def test_degisen_kosulda_eski_oneri_uygulanmaz(self):
        kimlik = self.oneri("orta")["id"]
        self.kur(dokum(claude={"durum": "yok", "modeller": [], "kota": []}))
        with self.assertRaises(S.SecimHatasi):
            S.onayla(self.root, [kimlik], NOW)
        self.assertFalse(S.kuruldu())

    def test_sec_adlari(self):
        for yazilan, ref in (("haiku", "claude:haiku#medium"), ("claude-haiku-5-5", "claude:haiku#medium"),
                             ("opencode:opencode-go/glm-5.4#high", "opencode:opencode-go/glm-5.4#high"),
                             ("glm-5.4", "opencode:opencode-go/glm-5.4#medium"), ("codex:gpt-6-luna", "codex:gpt-6-luna#medium"),
                             ("gemini-4-carbon#high", "agy:gemini-4-carbon-high"), ("GPT-6-LUNA", "codex:gpt-6-luna#medium")):
            self.assertEqual(S._cozumle(S.envanter(), "orta", yazilan), ref)
        for kotu in ("yok-boyle", "haiku#cok", "deepseek-v4.1-flash#max", "codex:haiku", ""):
            with self.assertRaises(S.SecimHatasi):
                S.sec("hafif", kotu, NOW)
        d = dokum()
        d["araclar"]["opencode"]["modeller"].append(m("opencode", "openrouter/glm-5.4", 5, "2026-12-03", havuz="openrouter"))
        self.kur(d)
        with self.assertRaisesRegex(S.SecimHatasi, "birden çok"):
            S._cozumle(S.envanter(), "orta", "glm-5.4")

    def test_virgullu_liste_zinciri_bastan_yazar(self):
        S.sec("orta", "sonnet", NOW)
        S.sec("orta", "gpt-6.2-sol#high,haiku", NOW)
        self.assertEqual(S.ayar()["kademeler"]["orta"], ["codex:gpt-6.2-sol#high", "claude:haiku#medium"])

    def test_dortten_uzun_liste_sessizce_kesilmez(self):
        with self.assertRaisesRegex(S.SecimHatasi, "en çok 4"):
            S.sec("hafif", "haiku,sonnet,opus,gpt-6-luna,gpt-6.2-sol", NOW)
        self.assertEqual(S.ayar()["kademeler"], {})

    def test_bozuk_tablo_ezilmez(self):
        S.ayar_yolu().parent.mkdir(parents=True, exist_ok=True)
        for bozuk in ("{", '{"kademeler": {"hafif": ["--tehlikeli"]}}', "[]", '{"red": 5}', '{"gecmis": 7}'):
            S.ayar_yolu().write_text(bozuk, encoding="utf-8", newline="\n")
            with self.assertRaises(S.SecimHatasi):
                S.sec("hafif", "haiku", NOW)
            self.assertEqual(S.ayar_yolu().read_text(encoding="utf-8"), bozuk)


class Cozum(Taban):
    def setUp(self):
        super().setUp()
        self.tablo(hafif=["claude:haiku#medium", "codex:gpt-6-luna#medium", "opencode:opencode-go/deepseek-v4.1-flash#low"])

    def refler(self, **k):
        return [h["cli"] for h in S.coz("hafif", self.root, NOW, **k)[0]]

    def test_sira_haric_ve_arac_suzgeci(self):
        self.assertEqual(self.refler(), ["claude", "codex", "opencode"])
        self.assertEqual(self.refler(haric="claude"), ["codex", "opencode"])
        self.assertEqual(self.refler(araclar=("claude", "opencode")), ["claude", "opencode"])

    def test_dolu_kota_atlanir_sifirlaninca_doner(self):
        self.kota("claude", 0.97, 0)
        z, notlar = S.coz("hafif", self.root, NOW)
        self.assertEqual([h["cli"] for h in z], ["codex", "opencode"])
        self.assertIn("claude kotası %97 dolu", notlar[0])
        sonra = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(RESET + 60))
        self.assertEqual(S.coz("hafif", self.root, sonra)[0][0]["cli"], "claude")

    def test_hepsi_doluysa_ust_kademe_o_da_doluysa_durur(self):
        for h in ("claude", "openai", "opencode-go"):
            self.kota(h, 1.0, 0)
        z, notlar = S.coz("hafif", self.root, NOW)
        self.assertEqual([h["ref"] for h in z], ["agy:gemini-4-carbon-low"])
        self.assertIn("geçici olarak güçlü kademe", notlar[-1])
        self.kota("agy-gemini", 1.0, 0)  # eski kayıtlar: araçlar bugün okunamadı, bilgi kesin değil
        (self.bin / "codex").unlink(missing_ok=True)
        (self.bin / "codex.cmd").unlink(missing_ok=True)
        self.assertEqual(self.refler(), [])

    def test_guclu_is_alt_kademeye_dusmez(self):
        self.tablo(guclu=["claude:opus#low"])
        self.kota("claude", 1.0, 0)
        self.assertEqual(S.coz("guclu", self.root, NOW)[0], [])

    def test_sohbetteki_ret_o_pencereyi_kapatir(self):
        self.gunluk({"ts": gun(0), "t": "red", "h": "claude", "p": "claude", "pen": "7g-opus", "tip": "rate_limit", "s": RESET})
        self.assertEqual(self.refler()[0], "claude")
        self.assertNotIn("claude", [h["cli"] for h in S.coz("guclu", self.root, NOW)[0]])

    def test_engelde_ucretli_havuza_gecilmez(self):
        self.tablo(hafif=["opencode:opencode-go/deepseek-v4.1-flash", "opencode:openrouter/x-pro"])
        r = devir_is.basla("opencode", "terminal", "oku", "x", model="opencode-go/deepseek-v4.1-flash")
        devir_is.bitir(r["id"], devir.Sonuc("opencode", "terminal", False, "GoUsageLimitError", None, 1, 1.0, {}))
        self.assertNotIn("opencode:openrouter/x-pro", [h["ref"] for h in S.coz("hafif", self.root, NOW)[0]])

    def test_engelli_cli_atlanir(self):
        r = devir_is.basla("claude", "terminal", "oku", "x")
        devir_is.bitir(r["id"], devir.Sonuc("claude", "terminal", False, "Not logged in · Please run /login", None, 1, 1.0, {}))
        self.assertEqual(self.refler(), ["codex", "opencode"])

    def test_tablo_yokken_onerilen_sira_kaydedilmeden_kullanilir(self):
        z, notlar = S.coz("orta", self.root, NOW)
        self.assertEqual(z[0]["ref"], "claude:sonnet#medium")
        self.assertIn("onaylanmadı", notlar[0])
        self.assertNotIn("orta", S.ayar()["kademeler"])
        S.reddet(self.root, [self.oneri("orta")["id"]], NOW)  # reddedilen sıra geçici olarak da kullanılmaz
        self.assertEqual(S.coz("orta", self.root, NOW), ([], []))
        self.assertRaises(S.SecimHatasi, S.cli_icin, "orta", "claude", self.root, NOW)

    def test_cli_icin(self):
        self.assertEqual(S.cli_icin("hafif", "codex", self.root, NOW), ("gpt-6-luna", "medium"))
        self.assertEqual(S.cli_icin("guclu", "agy", self.root, NOW), ("gemini-4-carbon-low", None))
        self.assertRaises(S.SecimHatasi, S.cli_icin, "hafif", "agy", self.root, NOW)


class AnlikKota(Taban):
    """Gün içinde biten kota, günlük taramayı beklemeden iş başlarken görülür; geçiş geçicidir."""

    def setUp(self):
        super().setUp()
        self.tablo(hafif=["claude:haiku#medium", "codex:gpt-6-luna#medium"], orta=["claude:sonnet#medium"],
                   guclu=["agy:gemini-4-carbon-low"])
        self.dolu, self.okunan = {}, []
        havuz = {"claude": "claude", "codex": "openai", "agy": "agy-gemini"}

        def oku(cli):
            self.okunan.append(cli)
            return [(havuz[cli], "5s", *self.dolu[cli])] if cli in self.dolu else []
        for hedef in (mock.patch.dict(os.environ, {"BELLEK_MODEL_TARA": ""}),
                      mock.patch.dict(T._KOTA_OKUYUCU, {c: (lambda c=c: oku(c)) for c in havuz})):
            hedef.start()
            self.addCleanup(hedef.stop)

    def an(self, dk):
        return S._iso(S._epoch(NOW) + dk * 60)

    def coz(self, dk=0):
        z, notlar = S.coz("hafif", self.root, self.an(dk))
        return [h["ref"].partition("#")[0] for h in z], notlar

    def test_kota_biter_gecer_acilinca_doner(self):
        self.dolu["claude"] = (0.4, None)
        self.assertEqual(self.coz()[0][0], "claude:haiku")
        self.assertEqual(self.okunan, ["claude", "codex"])  # yedek de denetlenir
        self.dolu["claude"] = (1.0, int(S._epoch(self.an(60))))
        self.assertEqual(self.coz(5)[0][0], "claude:haiku")  # son bakış taze: yeniden okunmaz
        self.assertEqual(self.okunan, ["claude", "codex"])
        z, notlar = self.coz(12)
        self.assertEqual(z, ["codex:gpt-6-luna"])
        self.assertIn("claude kotası %100 dolu, açılış", notlar[0])
        self.assertEqual(S.ayar()["kademeler"]["hafif"][0], "claude:haiku#medium")  # tablo değişmedi
        self.dolu["claude"] = (0.0, None)
        self.assertEqual(self.coz(61)[0][0], "claude:haiku")

    def test_kademe_doluysa_ust_kademe_hepsi_doluysa_ilk_acilis(self):
        for c, dk in (("claude", 90), ("codex", 30)):
            self.dolu[c] = (0.99, int(S._epoch(self.an(dk))))
        z, notlar = self.coz()
        self.assertEqual(z, ["agy:gemini-4-carbon-low"])
        self.assertIn("geçici olarak güçlü kademe", notlar[-1])
        self.dolu["agy"] = (1.0, int(S._epoch(self.an(300))))
        z, notlar = self.coz(11)
        self.assertEqual(z, [])
        self.assertIn(f"ilk açılacak gpt-6-luna, {S._saat(S._epoch(self.an(30)))}", notlar[-1])
        d = S.durum(self.root, self.an(11))
        self.assertIsNone(d["kademeler"][0]["simdi"])
        self.assertEqual(self.coz(31)[0], ["codex:gpt-6-luna"])

    def test_okunamayan_kota_eskisini_silmez_ve_isi_durdurmaz(self):
        self.dolu["claude"] = (1.0, int(S._epoch(self.an(120))))
        self.assertEqual(self.coz()[0], ["codex:gpt-6-luna"])
        del self.dolu["claude"]
        self.assertEqual(self.coz(15)[0], ["codex:gpt-6-luna"])
        with mock.patch.dict(T._KOTA_OKUYUCU, {"claude": mock.Mock(side_effect=ValueError)}):
            self.assertEqual(self.coz(30)[0], ["codex:gpt-6-luna"])
            self.assertEqual(self.coz(121)[0][0], "claude:haiku")

    def test_engel_sonradan_okunan_bos_kotayla_kalkar(self):
        r = devir_is.basla("claude", "terminal", "oku", "x")
        with mock.patch.object(devir_is, "_simdi", return_value=NOW), mock.patch.object(devir_is.time, "time", return_value=S._epoch(NOW)):
            devir_is.bitir(r["id"], devir.Sonuc("claude", "terminal", False, "You've hit your usage limit", None, 1, 1.0, {}))
            self.dolu["claude"] = (0.1, None)
            self.assertEqual(self.coz(1)[0], ["codex:gpt-6-luna"])  # takılmadan hemen sonraki okumaya güvenilmez
            self.assertEqual(self.coz(12)[0][0], "claude:haiku")

    def test_bozuk_kota_dosyasi_isi_durdurmaz(self):
        self.dolu["claude"] = (0.2, None)
        for bozuk in ({"an": "x", "kota": [{}]}, {"bakis": "x"}, {"an": 1, "kota": [{"havuz": "claude"}]}, {"an": 1, "kota": 5}, 7, None,
                      {"an": 1, "kota": [{"havuz": "claude", "pencere": "5s", "kullanim": True}]}):
            T.yaz("kota", {"claude": bozuk, "yok": 3})
            self.assertEqual(self.coz()[0][0], "claude:haiku", bozuk)
        self.assertEqual(set(T.oku("kota")), {"claude", "codex"})

    def test_saat_geri_alininca_ileri_tarihli_okuma_kalmaz(self):
        self.dolu["claude"] = (1.0, int(S._epoch(self.an(5000))))
        self.assertEqual(self.coz(2880)[0], ["codex:gpt-6-luna"])
        self.dolu["claude"] = (0.0, None)
        self.assertEqual(self.coz()[0][0], "claude:haiku")

    def test_zamanlanmis_is_hepsi_doluyken_model_acmaz(self):
        for c in ("claude", "agy"):
            self.dolu[c] = (1.0, int(time.time()) + 7200)
        is_ = {"kademe": "hafif", "ajan": "claude", "vault": str(self.root), "mod": "oku"}
        with mock.patch.object(zamanla_kosu, "_dagit") as d:
            r = zamanla_kosu._zincir(self.root, is_, "x", time.monotonic() + 600, None)
        d.assert_not_called()
        self.assertEqual(r["durum"], "kota")  # sonra kendiliğinden yeniden denenir
        self.assertIn("ilk açılacak", r["metin"])

    def test_zamanlanmis_is_takilinca_kademenin_kalanini_ve_ust_kademeyi_dener(self):
        self.tablo(hafif=["claude:haiku", "claude:sonnet", "agy:gemini-4-carbon-low", "opencode:opencode-go/deepseek-v4.1-flash"],
                   orta=["agy:gemini-4-carbon-high"])
        is_ = {"kademe": "hafif", "ajan": "claude", "vault": str(self.root), "mod": "yaz"}
        kota = devir.Sonuc("x", "terminal", False, "You've hit your usage limit", None, 1, 1.0, {})
        yarim = devir.Sonuc("x", "terminal", False, "You've hit your usage limit", None, 1, 300.0, {})
        tamam = devir.Sonuc("x", "terminal", True, "oldu", None, 0, 1.0, {})
        for sonuclar, n, durum in (([kota] * 4 + [tamam], 5, "tamam"), ([kota] * 5, 5, "kota"), ([kota, yarim], 2, "basarisiz")):
            with mock.patch.object(zamanla_kosu, "_dagit", side_effect=sonuclar) as d:
                r = zamanla_kosu._zincir(self.root, is_, "x", time.monotonic() + 3600, None)
            denenen = [c.args[2][:2] for c in d.call_args_list]
            self.assertEqual((len(denenen), len(set(denenen)), r["durum"]), (n, n, durum), denenen)
        self.assertEqual(denenen[0], ("claude", "haiku"))

    def test_kapatilabilir_ve_yalniz_yuksek_okuma_gunluge_yazilir(self):
        self.dolu["claude"] = (0.5, None)
        self.coz()
        p = Path(self.root) / "log" / "istatistik.jsonl"
        self.assertFalse(p.exists())
        self.dolu["claude"] = (0.85, None)
        self.coz(11)
        self.assertEqual(len(p.read_text(encoding="utf-8").splitlines()), 1)
        with mock.patch.dict(os.environ, {"BELLEK_MODEL_TARA": "0"}):
            self.coz(30)
        self.assertEqual(self.okunan, ["claude", "codex", "claude", "codex"])


class Devret(Taban):
    def setUp(self):
        super().setUp()
        self.tablo(hafif=["claude:haiku#medium", "codex:gpt-6-luna#high"])

    def devret(self, *a, code=0):
        import contextlib
        import io
        from bellek import cli
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            r = cli.main(["devret", "--vault", str(self.root), "--no-record", "--json", *a])
        self.assertEqual(r, code, err.getvalue())
        return out.getvalue(), err.getvalue()

    def argv(self, i=-1):
        return self.cagrilar()[i]["argv"]

    def test_kademe_araci_ve_modeli_secer(self):
        out, err = self.devret("--kademe", "hafif", "özetle")
        self.assertEqual(json.loads(out)["to"], "claude")
        a = self.argv()
        self.assertEqual((a[a.index("--model") + 1], a[a.index("--effort") + 1]), ("haiku", "medium"))
        self.assertIn("hafif iş", err)

    def test_cagiran_atlanir(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            self.assertEqual(json.loads(self.devret("--kademe", "hafif", "x")[0])["to"], "codex")
        self.assertIn('model_reasoning_effort="high"', self.argv())

    def takilan(self, sn, **extra):
        """claude kotaya takılır (`sn` saniye çalıştıktan sonra), ötekiler gerçekten koşar."""
        gercek = devir.run

        def run(to, *a, **k):
            if to == "claude":
                return devir.Sonuc("claude", "terminal", False, "You've hit your usage limit", None, 1, sn, {"mode": k["mode"], **extra})
            return gercek(to, *a, **k)
        return mock.patch.object(devir, "run", side_effect=run)

    def test_kotada_siradaki_model_ve_tek_cikti(self):
        with self.takilan(1.0) as r:
            out, err = self.devret("--kademe", "hafif", "özetle")
        self.assertEqual(json.loads(out)["to"], "codex")  # düşen deneme çıktıya ikinci bir JSON eklemez
        self.assertEqual([(c.args[0], c.args[1]) for c in r.call_args_list], [("claude", "özetle"), ("codex", "özetle")])
        self.assertIn("kotaya takıldı", err)

    def test_yarim_kalan_yazma_isi_kalan_yerden_surer(self):
        for sn in (300.0, 1.0):  # hızlı düşen model de bir dosyayı değiştirmiş olabilir
            with self.takilan(sn) as r, mock.patch.object(devir_is, "engeller", return_value={}):
                self.devret("--mode", "yaz", "--kademe", "hafif", "düzelt")
            gorev = r.call_args_list[1].args[1]
            self.assertIn("claude-haiku-5-5 başladı", gorev)
            self.assertIn("baştan yapma", gorev)
            self.assertTrue(gorev.startswith("düzelt\n"))  # iş listesi ve kayıt önce asıl görevi gösterir

    def test_hepsi_takilirsa_son_sonuc_bir_kez_yazilir(self):
        kotu = lambda to, *a, **k: devir.Sonuc(to, "terminal", False, "You've hit your usage limit", None, 1, 1.0, {})
        with mock.patch.object(devir, "run", side_effect=kotu) as r:
            out, _ = self.devret("--kademe", "hafif", "x", code=1)
        self.assertFalse(json.loads(out)["ok"])
        self.assertEqual(len({c.kwargs["model"] for c in r.call_args_list}), r.call_count)  # hiçbir model iki kez denenmez
        self.tablo(hafif=["claude:haiku"], orta=["claude:opus#medium"], guclu=["claude:opus#low"])
        with mock.patch.object(devir, "run", side_effect=kotu) as r, mock.patch.object(devir_is, "engeller", return_value={}):
            self.devret("--kademe", "hafif", "x", code=1)
        self.assertEqual([c.kwargs["model"] for c in r.call_args_list], ["haiku", "opus"])  # efor farkı ayrı deneme sayılmaz

    def test_siradaki_hic_baslamazsa_ilk_sonuc_yine_yazilir(self):
        def run(to, *a, **k):
            if to == "claude":
                return devir.Sonuc("claude", "terminal", False, "You've hit your usage limit", None, 1, 300.0, {"mode": "yaz"})
            raise devir.DevirError("istem çok uzun")
        with mock.patch.object(devir, "run", side_effect=run):
            out, err = self.devret("--mode", "yaz", "--kademe", "hafif", "x", code=1)
        self.assertEqual(json.loads(out)["to"], "claude")
        self.assertIn("istem çok uzun", err)

    def test_inceleme_de_siradakine_gecer(self):
        import subprocess
        p = self.tmp / "proje"
        p.mkdir()
        for a in (["init", "-q"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "ilk"]):
            subprocess.run(["git", "-C", str(p), *a], check=True)
        (p / "a.py").write_text("x = 1\n", encoding="utf-8", newline="\n")
        subprocess.run(["git", "-C", str(p), "add", "a.py"], check=True)
        with self.takilan(1.0) as r:
            out, _ = self.devret("--review", "--kademe", "hafif", "-d", str(p), "x ekle", code=1)
        self.assertEqual([c.args[0] for c in r.call_args_list], ["claude", "codex"])
        self.assertEqual((r.call_args.kwargs["model"], r.call_args.kwargs["efor"]), ("gpt-6-luna", "high"))
        self.assertEqual(json.loads(out)["to"], "codex")
        # Kademede tek model varsa üst kademeye çıkar; engel yalnız hata listesinde yazsa da görülür.
        self.tablo(hafif=["claude:haiku#low"], orta=["claude:haiku#high", "codex:gpt-6.2-sol#medium"])
        kotu = devir.Sonuc("claude", "terminal", False, "başarısız", None, 1, 1.0, {"errors": ["You've hit your usage limit"]})
        with mock.patch.object(devir, "run", side_effect=[kotu, devir.Sonuc("codex", "terminal", True, "x", None, 0, 1.0, {})]) as r:
            self.devret("--review", "--kademe", "hafif", "-d", str(p), "x ekle", code=1)
        self.assertEqual([(c.args[0], c.kwargs["model"]) for c in r.call_args_list], [("claude", "haiku"), ("codex", "gpt-6.2-sol")])

    def test_siradan_hata_sonrakine_gecirmez(self):
        kotu = devir.Sonuc("claude", "terminal", False, "dosya yok", None, 1, 1.0, {})
        with mock.patch.object(devir, "run", return_value=kotu) as r:
            self.devret("--kademe", "hafif", "x", code=1)
        self.assertEqual(r.call_count, 1)

    def test_hedefle_kademe_ve_elle_model_ustun(self):
        self.devret("--to", "codex", "--kademe", "hafif", "x")
        self.assertIn("gpt-6-luna", self.argv())
        self.devret("--to", "codex", "--kademe", "hafif", "--model", "gpt-6.3-astra", "x")
        self.assertIn("gpt-6.3-astra", self.argv())
        self.assertNotIn("gpt-6-luna", self.argv())

    def test_suruda_hedef_basina_model_ve_efor(self):
        self.devret("--to", "claude,codex", "--kademe", "hafif", "--model", "claude=sonnet", "x")
        a = {("codex" if "exec" in c["argv"] else "claude"): " ".join(c["argv"]) for c in self.cagrilar()}
        self.assertIn("--model sonnet", a["claude"])
        self.assertNotIn("--effort", a["claude"])
        self.assertIn('-m gpt-6-luna -c model_reasoning_effort="high"', a["codex"])

    def test_yanlis_kullanim(self):
        self.assertIn("--kademe", self.devret("x", code=2)[1])
        self.assertIn("--to da verin", self.devret("--kademe", "hafif", "--model", "a", "x", code=2)[1])
        self.assertIn("--devam", self.devret("--kademe", "hafif", "--devam", "o1", "x", code=2)[1])


class Zamanli(Taban):
    def is_(self, **k):
        return zamanla.hazirla(self.root, "is", "özetle", simdi=zamanla.an(NOW), saat="09:00", **k)

    def test_kademe_kosuda_cozulur(self):
        self.tablo(hafif=["codex:gpt-6-luna", "opencode:opencode-go/glm-5.4#high", "claude:haiku#medium"])
        i = self.is_(kademe="hafif")
        self.assertEqual(zamanla_kosu._halkalar(i), [("opencode", "opencode-go/glm-5.4", "high"), ("claude", "haiku", "medium")])
        self.tablo(hafif=["claude:haiku#low"])
        self.assertEqual(zamanla_kosu._halkalar(i), [("claude", "haiku", "low")])  # tablo değişince iş de değişir
        self.tablo(hafif=["codex:gpt-6-luna"])  # zamanlı iş codex ile koşmaz
        self.assertEqual(zamanla_kosu._halkalar(i), [])
        self.kur({})
        with S._kilit():
            S._kaydet({"kademeler": {}, "gecmis": [], "red": {}})
        self.assertEqual(zamanla_kosu._halkalar(i), [])
        S.ayar_yolu().write_text("{", encoding="utf-8", newline="\n")
        self.assertEqual(zamanla_kosu._halkalar(i), [])

    def test_tek_basina_verilir_ve_izin_ozeti(self):
        with self.assertRaises(zamanla.ZamanlaError):
            self.is_(kademe="hafif", model="haiku")
        duz = self.is_()
        eski = {k: v for k, v in duz.items() if k != "kademe"}
        self.assertEqual(zamanla._izin_ozeti(duz), zamanla._izin_ozeti(eski))  # 0.143 onayları geçerli kalır
        self.assertNotEqual(zamanla._izin_ozeti(duz), zamanla._izin_ozeti(self.is_(kademe="hafif")))
        self.assertGreater(zamanla.sure_siniri(self.is_(kademe="hafif")), zamanla.sure_siniri(duz))

    def test_onayli_is_onaydaki_araclarin_disina_cikmaz(self):
        self.tablo(orta=["claude:sonnet", "codex:gpt-6.2-sol"])
        (self.bin / "agy").unlink()
        i = self.is_(kademe="orta", yaz=True)
        self.assertEqual(i["araclar"], ["claude", "opencode"])
        self.assertIn("araç: claude ya da opencode", zamanla.onay_istegi("is", i)["metin"])
        fake_cli(self.bin, "agy", "", FAKE)
        self.tablo(orta=["agy:gemini-4-carbon-low", "opencode:opencode-go/glm-5.4"])  # tabloyu sonradan ajan değiştirdi
        self.assertEqual([h[0] for h in zamanla_kosu._halkalar(i)], ["opencode"])
        self.assertNotEqual(zamanla._izin_ozeti(i), zamanla._izin_ozeti({**i, "araclar": ["agy", "claude"]}))
        self.assertIsNone(self.is_(kademe="orta")["araclar"])  # salt okunur iş tablodaki her aracı kullanır

    def test_bozuk_dokum_isi_baslatmaz(self):
        i = self.is_(kademe="hafif")
        self.kur({"araclar": [1]})
        self.assertEqual(zamanla_kosu._halkalar(i), [])

    def test_var_olan_is_baglanir(self):
        i = zamanla.kademe_ver(self.is_(ajan="opencode", model="a/b", zincir="claude"), "orta")
        self.assertEqual((i["kademe"], i["model"], i["zincir"], i["istem"]), ("orta", None, [], "özetle"))
        self.assertIn("orta kademe", zamanla.ajan_metni(i))


class Tetik(Taban):
    def test_gunde_bir_ayrik(self):
        p = mock.Mock()
        with mock.patch.dict(os.environ, {"BELLEK_MODEL_TARA": ""}):
            self.assertTrue(S.spawn_tara(self.root, NOW, popen=p))
            self.assertFalse(S.spawn_tara(self.root, NOW, popen=p))
            self.assertTrue(S.spawn_tara(self.root, "2026-12-30T10:00:01Z", popen=p))
            with mock.patch.dict(os.environ, {devir.DEPTH_ENV: "1"}):
                self.assertFalse(S.spawn_tara(self.root, "2027-01-30T10:00:01Z", popen=p))
        self.assertEqual(p.call_args.args[0][-5:], ["model", "tara", "--oto", "--vault", str(self.root)])
        self.assertFalse(S.spawn_tara(self.root, "2027-02-01T10:00:00Z", popen=p))  # BELLEK_MODEL_TARA=0

    def test_ayni_anda_acilan_oturumlar_tek_tarama_baslatir(self):
        import threading
        p, kapi = mock.Mock(), threading.Barrier(6)

        def ac():
            kapi.wait()
            S.spawn_tara(self.root, NOW, popen=p)
        with mock.patch.dict(os.environ, {"BELLEK_MODEL_TARA": ""}):
            isler = [threading.Thread(target=ac) for _ in range(6)]
            for t in isler:
                t.start()
            for t in isler:
                t.join()
        self.assertEqual(p.call_count, 1)

    def test_tara_kotayi_gunluge_ve_onerileri_ozete_yazar(self):
        d = dokum()
        d["araclar"]["agy"]["kota"] = [{"havuz": "agy-gemini", "pencere": "7g", "kullanim": 0.9, "sifirlanma": RESET}]
        with mock.patch.object(T, "tara", side_effect=lambda now, **k: T.yaz("envanter", d) or d):
            S.tara(self.root, NOW)
        son = json.loads((Path(self.root) / "log" / "istatistik.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((son["t"], son["h"], son["p"], son["y"]), ("kota", "agy", "agy-gemini", 0.9))
        self.assertEqual(len(T.oku("durum")["bekleyen"]), 3)


class Bildirim(Taban):
    def setUp(self):
        super().setUp()
        e = mock.patch.dict(os.environ, {"BELLEK_MODEL_TARA": ""})
        e.start()
        self.addCleanup(e.stop)

    def test_taramayi_kapatana_oneri_soylenmez(self):
        S.haber_yaz(self.root, NOW)
        with mock.patch.dict(os.environ, {"BELLEK_MODEL_TARA": "0"}):
            self.assertEqual(S.bildirim(NOW), "")
        self.assertTrue(S.bildirim(NOW))  # hak harcanmadı

    def test_uc_kez_uc_gun_arayla(self):
        S.haber_yaz(self.root, NOW)
        ilk = S.bildirim(NOW)
        self.assertIn("model onayla", ilk)
        self.assertEqual(ilk.count("\n- "), 3)
        self.assertLess(len(ilk), 1500)
        self.assertEqual(S.bildirim("2026-12-30T10:00:00Z"), "")
        for g in ("2027-01-02", "2027-01-06"):
            self.assertTrue(S.bildirim(f"{g}T10:00:00Z"))
        self.assertEqual(S.bildirim("2027-02-06T10:00:00Z"), "")

    def test_esikte_gidip_gelen_oneri_her_gun_soylenmez(self):
        S.onayla(self.root, ["hepsi"], NOW)
        say = 0
        for g in range(1, 11):
            now = f"2027-01-{g:02d}T10:00:00Z"
            T.yaz("durum", {**T.oku("durum"), "bekleyen": [{"id": f"orta-{g % 2}", "metin": "x"}] if g % 3 else []})
            say += bool(S.bildirim(now))
        self.assertLessEqual(say, 4)

    def test_kanca_oturumda_bir_kez_devirde_hic(self):
        S.haber_yaz(self.root, NOW)

        def tur(sid, **ortam):
            with mock.patch.dict(os.environ, ortam):
                return hook.handle("claude", self.root, {"hook_event_name": "UserPromptSubmit", "session_id": sid, "prompt": "merhaba",
                                                         "cwd": str(self.root)}, None, NOW)
        self.assertNotIn("bellek model:", tur("d", **{devir.DEPTH_ENV: "1"}) or "")
        self.assertIn("bellek model:", tur("a"))
        self.assertNotIn("bellek model:", tur("a") or "")

    def test_karardan_sonra_susar(self):
        S.haber_yaz(self.root, NOW)
        S.onayla(self.root, ["hepsi"], NOW)
        S.haber_yaz(self.root, NOW)
        self.assertEqual(S.bildirim(NOW), "")


class Olcum(Taban):
    def test_kisa_is_ve_fark(self):
        def adim(o, model, n, tok, k="devir"):
            return {"ts": gun(2), "t": "adim", "h": "claude", "o": o, "r": "kok", "k": k, "p": "claude", "m": model, "n": n, "tok": tok}
        self.assertIsNone(S.olcum(self.root, NOW))
        self.gunluk(adim("kisa", "claude-opus-5-6", 3, [100000, 1000, 0, 0, 0]), adim("uzun", "claude-opus-5-6", 50, [0, 100000, 0, 0, 0]),
                    adim("ucuz", "claude-haiku-5-5", 2, [0, 10, 0, 0, 0]), adim("sohbet", "claude-opus-5-6", 9, [0, 9, 0, 0, 0], k="oturum"))
        d = S.olcum(self.root, NOW)
        self.assertEqual((d["is"], d["kademe"], d["kisa"]), (3, {"hafif": 1, "orta": 0, "guclu": 2}, 1))
        self.assertEqual((d["kisa_usd"], d["kisa_hafif_usd"]), (0.42, 0.01))
        self.assertIn("1 tanesi kısa işti", S.olcum_metni(d))


class Gorunum(Taban):
    def test_durum_liste_ve_json_sozlesmesi(self):
        S.onayla(self.root, [self.oneri("hafif")["id"]], NOW)
        self.kota("claude", 0.99, 0)
        with mock.patch.object(zamanla, "yukle", return_value={"gece": {"model": None}, "b": {"model": "x"}, "c": {"kademe": "hafif"}}):
            d = S.durum(self.root, NOW)
        json.dumps(d)
        h = d["kademeler"][0]["zincir"][0]
        self.assertEqual((h["ref"], h["durum"]), ("claude:haiku#medium", "kota"))
        self.assertEqual((d["kuruldu"], d["geri_var"], len(d["oneriler"]), len(d["araclar"])), (True, True, 2, 4))
        self.assertIn("1 zamanlanmış iş", " ".join(d["bilgi"]))
        liste = S.liste(self.root, NOW, "hafif")
        self.assertTrue(liste[0]["onerilir"])
        self.assertEqual({x["kademe"] for x in liste}, {"hafif"})

    def test_sohbet_notu(self):
        self.gunluk(*({"ts": gun(g), "t": "adim", "h": "claude", "o": "s", "r": "kok", "k": "oturum", "p": "claude",
                       "m": "claude-opus-5-6", "n": 10, "tok": [0] * 5} for g in (1, 2, 3)))
        self.assertNotIn("sohbetlerinizin", " ".join(S.durum(self.root, NOW)["bilgi"]))
        self.kota("claude", 0.9, 1, 2, 3)
        self.assertIn("claude-sonnet-5-6 seçmek", " ".join(S.durum(self.root, NOW)["bilgi"]))

    def test_komut(self):
        import contextlib
        import io
        from bellek import cli

        def k(*a):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                kod = cli.main(["model", *a, "--vault", str(self.root)])
            return kod, out.getvalue()
        self.assertIn("Öneriler", k()[1])
        self.assertEqual(json.loads(k("sec", "hafif", "haiku", "--json")[1])["ok"], True)
        self.assertEqual(json.loads(k("coz", "hafif", "--json")[1])["zincir"][0]["model"], "haiku")
        kod, out = k("sec", "hafif", "yok-boyle", "--json")
        self.assertEqual((kod, json.loads(out)["ok"]), (2, False))
        self.assertIn("geri alındı", k("geri")[1])
        self.assertIn("Önerilenler", k("liste", "hafif")[1])


class GuvenliKademe(Taban):
    def test_gecmis_ucret_onayi_degil(self):
        self.gunluk({"ts": gun(1), "t": "adim", "p": "openrouter", "m": "x-pro"})
        ucretli = "opencode:openrouter/x-pro"
        self.assertNotIn(ucretli, [h["ref"].split("#")[0] for h in S.coz("orta", self.root, NOW)[0]])

    def test_kayitli_ucretli_yedege_gecilmez(self):
        self.tablo(orta=["claude:sonnet", "opencode:openrouter/x-pro"])
        self.assertEqual(S.coz("orta", self.root, NOW, araclar=["opencode"])[0], [])
        self.assertEqual(S.coz("orta", self.root, NOW, araclar=[])[0], [])

    def test_kota_ve_erisim_sorununda_sabit_arac(self):
        self.tablo(hafif=["claude:haiku"])
        self.kota("claude", 1.0, 0)
        with self.assertRaises(S.SecimHatasi):
            S.cli_icin("hafif", "claude", self.root, NOW)

    def test_zamanli_is_bozuk_tabloda_baslamaz(self):
        self.tablo(hafif=["claude:haiku"])
        S.ayar_yolu().write_text("{", encoding="utf-8", newline="\n")
        is_ = {"kademe": "hafif", "ajan": "claude", "vault": str(self.root)}
        with mock.patch.object(zamanla_kosu, "_dagit") as dagit:
            r = zamanla_kosu._zincir(self.root, is_, "x", time.monotonic() + 600, None)
        dagit.assert_not_called()
        self.assertEqual(r["durum"], "basarisiz")
        self.assertNotIn(str(self.root), r["metin"])

    def test_api_ayari_ve_kayip_model_yedek_olmaz(self):
        self.tablo(hafif=["claude:haiku", "codex:gpt-6-luna"])
        d = dokum()
        for m_ in d["araclar"]["codex"]["modeller"]:
            m_["kayip"] = True
        self.kur(d)
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "ozel-deneme"}):
            zincir, notlar = S.coz("hafif", self.root, NOW)
        self.assertEqual(zincir, [])
        self.assertNotIn("ozel-deneme", str(notlar))

    def test_eski_abonelik_isareti_ve_gecmis_yetmez(self):
        d = dokum()
        d["araclar"]["opencode"]["modeller"][-1]["abonelik"] = True
        self.kur(d)
        with self.assertRaises(S.SecimHatasi):
            S.sec("orta", "opencode:openrouter/x-pro", NOW)
        self.assertNotIn("openrouter/x-pro", str(S.liste(self.root, NOW)))
