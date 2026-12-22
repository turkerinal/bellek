"""S-187: sayaçlar günlük dosyalara yazılır; eski `log/counters.jsonl` yerinde kalır ve hep okunur."""
import contextlib
import io
import json
import os
from pathlib import Path
from unittest import mock

from bellek import audit, doctor, gizlilik, otonom, senkron, uyari, vcs

from .helpers import NOW, VaultCase
from .test_otosenkron import Gecis as _Gecis
from .test_vcs import VcsCase, git

D1, D2 = "2026-12-21T23:59:59Z", "2026-12-22T00:00:00Z"


def satir(ts, name="git_fail", **labels):
    return json.dumps({"ts": ts, "name": name, "value": 1, "labels": labels}, ensure_ascii=False, sort_keys=True) + "\n"


def ekle(root, ad, *satirlar):
    p = Path(root) / "log" / ad
    p.parent.mkdir(exist_ok=True)
    with open(p, "a", encoding="utf-8", newline="") as f:
        f.write("".join(satirlar))
    return p


class YazOku(VaultCase):
    def test_gun_donumunde_dosya_degisir_eski_dosyaya_yazilmaz(self):
        eski = ekle(self.root, "counters.jsonl", satir("2026-12-20T10:00:00Z", n="eski"))
        once = eski.read_bytes()
        audit.count(self.root, D1, "git_fail", n="gece")
        audit.count(self.root, D2, "git_fail", n="sabah")
        self.assertEqual(eski.read_bytes(), once)
        for ts, n in ((D1, "gece"), (D2, "sabah")):
            (r,) = (self.root / "log" / f"counters-{ts[:10]}.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual((json.loads(r)["ts"], json.loads(r)["labels"]["n"]), (ts, n))
        self.assertEqual([c["labels"]["n"] for c in audit.read_counters(self.root)], ["eski", "gece", "sabah"])

    def test_eski_surumlu_cihazin_sonradan_ekledigi_satir_zamanina_gore_okunur(self):
        audit.count(self.root, D1, "git_fail", n="1")
        audit.count(self.root, "2026-12-22T12:00:00Z", "git_fail", n="3")
        ekle(self.root, "counters.jsonl", satir("2026-12-22T06:00:00Z", n="2"), satir("2026-12-23T06:00:00Z", n="4"))
        self.assertEqual([c["labels"]["n"] for c in audit.read_counters(self.root)], ["1", "2", "3", "4"])

    def test_since_gereksiz_gunu_acmaz_eski_dosyayi_her_zaman_okur(self):
        ekle(self.root, "counters.jsonl", satir("2026-12-22T01:00:00Z", n="eski"))
        for g in ("19", "20", "21", "22"):
            audit.count(self.root, f"2026-12-{g}T12:00:00Z", "git_fail", n=g)
        acilan, oku = [], Path.read_text

        def izle(p, *a, **k):
            acilan.append(p.name)
            return oku(p, *a, **k)
        with mock.patch.object(Path, "read_text", izle):
            rows = audit.read_counters(self.root, since="2026-12-21T18:00:00Z")
        self.assertEqual([c["labels"]["n"] for c in rows], ["21", "eski", "22"])
        self.assertEqual(acilan, ["counters.jsonl", "counters-2026-12-21.jsonl", "counters-2026-12-22.jsonl"])

    def test_bozuk_satir_atlanir_dosya_ve_satir_no_bildirilir(self):
        audit.count(self.root, D2, "git_fail", n="a")
        ekle(self.root, "counters-2026-12-22.jsonl", "{bozuk\n", "[1]\n", satir("2026-12-22T01:00:00Z", n="b"))
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            rows = audit.read_counters(self.root)
        self.assertEqual([r if isinstance(r, list) else r["labels"]["n"] for r in rows], ["a", [1], "b"])
        self.assertIn("counters-2026-12-22.jsonl:2 bozuk satır", err.getvalue())

    def test_benzer_adli_dosya_okunmaz_tarihsiz_satir_kaybolmaz(self):
        ekle(self.root, "counters-yedek.jsonl", satir(D2))
        self.assertEqual(audit.read_counters(self.root), [])
        audit.count(self.root, "", "git_fail")
        self.assertEqual(len(audit.read_counters(self.root)), 1)
        self.assertTrue((self.root / "log" / "counters.jsonl").exists())

    def test_yeni_dosya_0600(self):
        if os.name == "nt":
            self.skipTest("POSIX izinleri")
        eski = os.umask(0o022)
        try:
            audit.count(self.root, D2, "git_fail")
        finally:
            os.umask(eski)
        self.assertEqual((self.root / "log" / "counters-2026-12-22.jsonl").stat().st_mode & 0o777, 0o600)

    def test_windows_kilidi_gunluk_dosyada_da_tutulur(self):
        from bellek import locking
        olay, yaz = [], os.write

        class Kilit:
            def __init__(self, path, timeout=None):
                olay.append(("kilit", Path(path).name))

            def __enter__(self):
                olay.append(("gir",))

            def __exit__(self, *a):
                olay.append(("çık",))

        def w(fd, veri):
            olay.append(("yaz",))
            return yaz(fd, veri)
        with mock.patch.object(audit, "_NT", True), mock.patch.object(locking, "WaitLock", Kilit), \
                mock.patch.object(audit.os, "write", w):
            audit.count(self.root, D2, "git_fail")
        self.assertEqual(olay, [("kilit", "append.lock"), ("gir",), ("yaz",), ("çık",)])
        self.assertEqual(len(audit.read_counters(self.root)), 1)

    def test_son_onaylar_iki_kaynaktan_yeniden_eskiye(self):
        audit.count(self.root, D1, "otonom_onay", komut="1", duzey="dugme")
        audit.count(self.root, "2026-12-22T12:00:00Z", "otonom_onay", komut="3", duzey="dugme")
        ekle(self.root, "counters.jsonl", "{bozuk\n", satir(D2), satir("2026-12-22T06:00:00Z", "otonom_onay", komut="2"))
        self.assertEqual([x["komut"] for x in otonom.son_onaylar(self.root)], ["3", "2", "1"])
        self.assertEqual([x["komut"] for x in otonom.son_onaylar(self.root, 2)], ["3", "2"])


class UyariAyni(VaultCase):
    """Aynı satırlar yalnız eski dosyadayken ve ikiye bölünmüşken uyarı sonucu aynıdır."""
    SATIRLAR = [("2026-12-01T00:00:00Z", "git_fail", {}), ("2026-12-16T00:00:00Z", "git_fail", {}),
                ("2026-12-17T00:00:00Z", uyari.COZULDU, {"uyari": "git_fail", "kanit": "ölçüldü ve düzeldi"}),
                ("2026-12-18T00:00:00Z", "git_fail", {"neden": "a"}), ("2026-12-19T00:00:00Z", "index_fail", {})]
    AN = "2026-12-22T12:00:00Z"

    def sonuc(self, bol):
        for p in (self.root / "log").glob("counters*.jsonl"):
            p.unlink()
        for i, (ts, ad, lb) in enumerate(self.SATIRLAR):
            ekle(self.root, f"counters-{ts[:10]}.jsonl" if i >= bol else "counters.jsonl", satir(ts, ad, **lb))
        rep = doctor.check(self.root, self.AN)
        d = (uyari.ozet(self.root, self.AN), rep["info"]["counters"], rep["info"]["uyari_cozulen"],
             [w for w in rep["warnings"] if "son 7 gün" in w])
        return d, uyari.kapat(self.root, self.AN, "git_fail", "ölçüldü ve düzeldi")

    def test_bolunme_sonucu_degistirmez(self):
        tek = self.sonuc(len(self.SATIRLAR))
        self.assertEqual((tek[0][0]["git_fail"]["acik"], tek[0][0]["git_fail"]["eski"], tek[1]), (1, 1, 1))
        for bol in range(len(self.SATIRLAR)):
            self.assertEqual(self.sonuc(bol), tek, bol)


class Denetim(VcsCase):
    REL = "log/counters-2026-12-22.jsonl"

    def setUp(self):
        super().setUp()
        vcs.init(self.root, NOW)

    def neden(self):
        return dict(vcs.guarded(self.root)).get(self.REL)

    def test_dogru_satir_gecer_yanlis_tarih_ve_bicim_isaretlenir(self):
        audit.count(self.root, D2, "git_fail")
        self.assertIsNone(self.neden())
        self.assertTrue(vcs.commit(self.root, D2, "sayaç")["committed"])
        self.assertIn(self.REL, git(self.root, "ls-files"))
        p = self.root / self.REL
        temiz = p.read_bytes()
        for ek, beklenen in ((satir(D1), "does not match the file date"), ('{"ts": "%s"}\n' % D2, "format is broken"),
                             ("bozuk\n", "is not JSON")):
            p.write_bytes(temiz + ek.encode("utf-8"))
            self.assertIn(beklenen, self.neden() or "")
        p.write_bytes(b"")
        self.assertIn("append-only", self.neden())
        p.write_bytes(temiz)
        self.assertIsNone(self.neden())

    def test_eski_dosyada_tarih_serbest(self):
        ekle(self.root, "counters.jsonl", satir(D1), satir(D2))
        self.assertEqual(vcs.guarded(self.root), [])

    def test_yok_sayilan_gunluk_dosya_bildirilir(self):
        with open(self.root / ".gitignore", "a", encoding="utf-8", newline="") as f:
            f.write("log/counters-*\n")
        self.assertIn("log/counters-2026-01-01.jsonl", dict(vcs.ignore_problems(self.root)))

    def test_gizlilik_taramasi_gunluk_dosyayi_kapsar(self):
        ekle(self.root, "counters-2026-12-22.jsonl", satir(D2, n="gh" + "p_" + "abcdefghijklmnopqrstuvwxyz0123456789"))
        self.assertIn(self.REL, [p for p, _ in vcs.working_suspects(self.root)["secret"]])
        git(self.root, "add", self.REL)
        git(self.root, "-c", "user.name=u", "-c", "user.email=u@x", "commit", "-qm", "x")
        self.assertIn(self.REL, git(self.root, "ls-tree", "-r", "--name-only", "HEAD"))
        self.assertEqual([s["path"] for s in gizlilik.push_check(self.root)["secrets"]], [self.REL])

    def test_servis_0_2_0_suzgeci_gurultu_uretmez(self):
        """bellek-servis 0.2.0 yalnız `['log/counters.jsonl']` ile biten uyarıyı eler. Yalnız sayaç kirliyken motor uyarı
        vermez; başka bir dosya da kirliyse uyarı eskisi gibi gelir."""
        def git_uyarisi():
            rep = doctor.check(self.root, D2)
            return rep, [w for w in rep["warnings"] if "commit edilmemiş" in w and not w.endswith("['log/counters.jsonl']")]
        ekle(self.root, "counters.jsonl", satir(D1))
        audit.count(self.root, D1, "vector_fallback")
        audit.count(self.root, D2, "vector_fallback")
        rep, w = git_uyarisi()
        self.assertEqual((rep["info"]["git"]["pending"], w), (3, []))
        (self.root / "pinned").mkdir(exist_ok=True)
        (self.root / "pinned" / "x.md").write_text("# x\n", encoding="utf-8", newline="")
        rep, w = git_uyarisi()
        self.assertEqual((rep["info"]["git"]["pending"], len(w)), (4, 1))


class IkiCihaz(_Gecis):
    def test_ayni_gune_yazan_iki_cihaz_ve_eski_surum_birlesir(self):
        ekle(self.root, "counters.jsonl", satir(D1, n="eski"))
        b = self.cihazlar()
        audit.count(self.root, "2026-12-22T01:00:00Z", "git_fail", n="A")
        ekle(b, "counters-2026-12-22.jsonl", satir("2026-12-22T02:00:00Z", n="B"))
        ekle(b, "counters.jsonl", satir("2026-12-22T03:00:00Z", n="B-eski"))
        for kok in (self.root, b, self.root):
            vcs.commit(kok, D2, "sayaç")
            res = senkron.run(kok, D2, push=True)
            self.assertFalse(res.get("push_hata"), res)
        for kok in (self.root, b):
            self.assertEqual([c["labels"]["n"] for c in audit.read_counters(kok) if c["name"] == "git_fail"],
                             ["eski", "A", "B", "B-eski"], kok)
            self.assertEqual(vcs.guarded(kok), [])
            self.assertNotIn("<<<<", (kok / "log" / "counters-2026-12-22.jsonl").read_text(encoding="utf-8"))


# Miras alınan testler kendi dosyasında koşar; burada yalnız yardımcılar kullanılır.
for _ad in [a for a in dir(_Gecis) if a.startswith("test_")]:
    setattr(IkiCihaz, _ad, None)
del _Gecis, VcsCase, VaultCase
