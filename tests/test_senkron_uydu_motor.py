"""Uydu, yöneticinin motor güncellemesini senkronla alır (S-128 P3): bulgu sayılmaz, sahtesi sayılır.

0.85.0 → main denemesinde (2026-12-13) yönetici `bellek update` yaptıktan sonra uydu ana dalı alınca motor, host ve
skill dosyalarının hepsi (31 yol) "motor dışı commit" bulgusu oldu; uydunun doctor'u HATA verdi ve etkileşimli
terminali olmayan uydu bunu kapatamadı. Cihaz adları uydurmadır; ağ yoktur.
"""

import subprocess
from pathlib import Path
from unittest import mock

from bellek import senkron, vcs

from .helpers import NOW
from .test_senkron_dalli import A, B, C, DalliCase, git


class UyduMotorGuncellemesi(DalliCase):
    def _motor_yaz(self, cihaz, surum, push_ana=False):
        root = self.roots[cihaz]
        p = Path(root) / ".bellek" / "motor" / "VERSION"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(surum + "\n", encoding="utf-8", newline="")
        with self.on(cihaz):
            res = vcs.commit(Path(root), NOW, f"bellek: motor → {surum}", trusted=(vcs.MOTOR_DIR,))
        self.assertTrue(res["committed"], res)
        if push_ana:
            r = git(root, "push", "-q", "origin", f"HEAD:refs/heads/{self.branch}")
            self.assertEqual(r.returncode, 0, r.stderr)

    def _acik(self, root):
        return [e["path"] for e in (vcs._load_state(Path(root)).get("open") or [])]

    def test_yoneticinin_motor_commiti_uyduda_bulgu_degil(self):
        self.sync(B)
        self._motor_yaz(A, "9.9.9")
        self.assertTrue(self.sync(A)["push"])
        res = self.sync(B)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["bulgu_sayisi"], 0, res["bulgular"])
        self.assertEqual(res.get("yonetici_motor_yollari"), [".bellek/motor/VERSION"])
        self.assertEqual(self._acik(self.b), [])
        self.assertTrue(res["push"], res)  # bulgu yok: uydu kendi dalını göndermeyi sürdürür

    def test_yonetici_damgasi_tasimayan_motor_degisikligi_bulgu_kalir(self):
        self.sync(B)
        self.sync(C)
        self._motor_yaz(C, "6.6.6", push_ana=True)  # uydu kuralı çiğneyip ana dala motor yazdı
        res = self.sync(B)
        self.assertIn(".bellek/motor/VERSION", [f["path"] for f in res["bulgular"]], res)
        self.assertNotIn(".bellek/motor/VERSION", res.get("yonetici_motor_yollari") or [])
        self.assertIn(".bellek/motor/VERSION", self._acik(self.b))

    def test_yonetici_olmayan_konu_bulgu_kalir(self):
        self.sync(B)
        p = self.a / ".bellek" / "motor" / "VERSION"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("1.2.3\n", encoding="utf-8", newline="")
        with self.on(A):
            git(self.a, "add", "-A")
            r = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@localhost", "-C", str(self.a),
                                "commit", "-q", "-m", f"elle motor\n\n{vcs.DEVICE_TRAILER}: {A}"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
        git(self.a, "push", "-q", "origin", f"HEAD:refs/heads/{self.branch}")
        res = self.sync(B)
        self.assertIn(".bellek/motor/VERSION", [f["path"] for f in res["bulgular"]], res)

    def test_eski_motorun_actigi_bulgu_sonraki_senkronda_kapanir(self):
        self.sync(B)
        self._motor_yaz(A, "9.9.8")
        self.sync(A)
        with mock.patch.object(senkron, "_yonetici_motor_guncellemesi", lambda r, b, t, f: (f, [])), \
                mock.patch.object(senkron, "_acik_motor_bulgularini_kapat", lambda r, t: []):
            ilk = self.sync(B)  # eski motorun davranışı: bulgu açık kalır
        self.assertIn(".bellek/motor/VERSION", self._acik(self.b), ilk)
        res = self.sync(B)
        self.assertEqual(self._acik(self.b), [])
        self.assertEqual(res.get("yonetici_motor_yollari"), [".bellek/motor/VERSION"])

    def test_gizli_bilgi_bulgusu_hic_dusmez(self):
        bulgu = [{"kind": "gizli", "path": ".bellek/motor/VERSION"}]
        kalan, kabul = senkron._yonetici_motor_guncellemesi(self.a, "HEAD", "HEAD", bulgu)
        self.assertEqual((kalan, kabul), (bulgu, []))

    def test_politika_kapsam_disi(self):
        self.assertFalse(senkron._motor_yazimi(vcs.POLICY_FILE))
        self.assertTrue(senkron._motor_yazimi(".bellek/motor/bellek/cli.py"))
