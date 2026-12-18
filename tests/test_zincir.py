"""S-138 süpersede zincirleri: ölçüm, okuma sırasında sona çözme, kenar birleştirme (kuru çalıştırma varsayılan).

Kök neden: adım adım düzeltilen dersler 5-13 halkalı elle `--supersedes` zincirleri kurdu; doctor uyarısı eşiği
geçen ESKİ ara halkaları adlandırıyordu (düzeltilecek baş görünmüyordu) ve motorda zinciri kısaltan resmi yol
yoktu. Kullanıcı kararı: eşik yükseltilmez, denetim gevşetilmez. Çözüm ekleyerek kısaltır: baş aynı içerikle
yeniden yazılır ve bütün eski halkaları doğrudan geçersiz kılar; eski dosyalar değişmez.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

from bellek import doctor, index, zincir
from .helpers import NOW, VaultCase, draft

BIN = Path(__file__).resolve().parents[1] / "bin" / "bellek"


def _t(i):
    return NOW.replace("12:00", f"12:{i:02d}")


class Zincir(VaultCase):
    def chain(self, n, word="halka", kind="fact", **kw):
        ids, prev = [], None
        for i in range(n):
            d = draft(f"{word} sürüm {i} ayrı{word}{i}x", kind=kind, source={"type": "tool", "ref": f"{word}:{i}"}, **kw)
            if prev:
                d.supersedes = [prev]
            (r,) = self.w(d, now=_t(i))
            self.assertEqual(r.status, "written", r.reason)
            prev = r.id
            ids.append(r.id)
        return ids

    def cli(self, *args, code=0, json_out=False):
        env = {**os.environ, "BELLEK_VAULT": str(self.root)}
        env.pop("CLAUDECODE", None)
        r = subprocess.run([sys.executable, str(BIN), *args, *(["--json"] if json_out else [])], capture_output=True,
                           text=True, timeout=120, env=env, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, code, f"{args}: {r.stdout[-400:]} {r.stderr[-400:]}")
        return json.loads(r.stdout) if json_out else r.stdout

    def warn(self):
        """S-165: zincir doctor'da uyarı değil bilgidir: eşik üstü başlar `info.supersede_chains.heads`."""
        sc = doctor.check(self.root, NOW)["info"].get("supersede_chains") or {}
        return [", ".join(sc["heads"])] if sc.get("heads") else []

    def gece(self):
        return zincir.birlestir_otomatik(self.root, _t(50))

    def test_doctor_names_chain_head_with_length(self):
        ids = self.chain(7)
        (w,) = self.warn()
        self.assertIn(f"{ids[-1]} (7)", w)  # düzeltilecek baş ve uzunluğu
        self.assertNotIn(ids[0], w)  # eski ara halkalar listeyi doldurmaz
        self.assertFalse([x for x in doctor.check(self.root, NOW)["warnings"] if "süpersede zinciri" in x])

    def test_threshold_unchanged_short_chain_silent(self):
        self.chain(4)
        self.assertEqual(self.warn(), [])

    def test_plan_writes_nothing(self):
        ids = self.chain(6)
        before = sorted(p.name for p in self.notes())
        conn = index.connect(self.root)
        try:
            pl = zincir.plan(conn, ids[-1])
        finally:
            conn.close()
        self.assertEqual(pl["length"], 6)
        self.assertEqual(pl["supersedes"], sorted(ids))
        self.assertEqual(sorted(p.name for p in self.notes()), before)
        self.assertEqual(len(self.warn()), 1)

    def test_removed_cli_command_is_tolerated(self):
        self.assertEqual(self.cli("zincir", "birlestir", "x"), "")

    def test_apply_collapses_without_touching_old_records(self):
        ids = self.chain(6)
        old = {p: p.read_bytes() for p in self.notes()}
        self.assertEqual(self.gece(), [ids[-1]])
        for p, b in old.items():  # eski kayıtlar birebir yerinde
            self.assertEqual(p.read_bytes(), b, p)
        conn = index.connect(self.root)
        try:
            st = index.validity(conn)
            new = [n for n, s in st.items() if s == "active"]
            self.assertEqual(len(new), 1)
            row = conn.execute("SELECT text, source_ref FROM notes_meta WHERE id=?", (new[0],)).fetchone()
            head = conn.execute("SELECT text, source_ref FROM notes_meta WHERE id=?", (ids[-1],)).fetchone()
            self.assertEqual((row["text"], row["source_ref"]), (head["text"], head["source_ref"]))
            self.assertTrue(all(st[i] == "superseded" for i in ids))
            self.assertEqual(zincir.depths(zincir.graph(conn))[new[0]], 2)
        finally:
            conn.close()
        self.assertEqual(self.warn(), [])
        self.assertEqual(doctor.check(self.root, NOW)["errors"], [])
        # Eski halkanın okuması zincirin ucuna çözülür.
        show = self.cli("show", ids[0], json_out=True)
        self.assertEqual(show["derived"]["latest"], [{"id": new[0], "state": "active"}])
        # Yeniden çalışmak bir şey yazmaz.
        self.assertEqual(self.gece(), [])

    def test_chain_grows_again_after_collapse_warns_again(self):
        ids = self.chain(6)
        self.gece()
        conn = index.connect(self.root)
        try:
            head = [n for n, s in index.validity(conn).items() if s == "active"][0]
        finally:
            conn.close()
        prev = head
        for i in range(3):  # 2 + 3 = 5: eşik yeniden aşılır, denetim gevşemedi
            d = draft(f"yeni halka {i} sonrakix{i}", source={"type": "tool", "ref": f"y:{i}"}, supersedes=[prev])
            (r,) = self.w(d, now=_t(30 + i))
            prev = r.id
        (w,) = self.warn()
        self.assertIn(f"{prev} (5)", w)

    def test_cycle_still_reported_and_not_collapsible(self):
        conn = index.connect(self.root)
        try:
            back = {"a": ["b"], "b": ["c"], "c": ["a"]}
            dep = zincir.depths(back)
            self.assertTrue(all(dep[x] == zincir.CYCLE for x in "abc"))
            self.assertFalse(any(zincir.collapsed(back, x) for x in "abc"))
            # Kendi kendini kapsayan baş da birleşik sayılmaz.
            self.assertFalse(zincir.collapsed({"a": ["a", "b"]}, "a"))
        finally:
            conn.close()

    def test_collapsed_definition(self):
        self.assertTrue(zincir.collapsed({"h": ["a", "b", "c"], "c": ["b"], "b": ["a"]}, "h"))
        self.assertFalse(zincir.collapsed({"h": ["c"], "c": ["b"], "b": ["a"]}, "h"))
        self.assertEqual(zincir.depths({"h": ["c"], "c": ["b"], "b": ["a"]})["h"], 4)
        self.assertEqual(zincir.depths({"h": ["a", "b", "c"], "c": ["b"], "b": ["a"]})["h"], 2)

    def test_long_chain_iterative(self):
        back = {f"n{i}": [f"n{i - 1}"] for i in range(1, 5000)}
        self.assertEqual(zincir.depths(back)["n4999"], 5000)

    def test_refuses_non_head_and_inactive(self):
        ids = self.chain(3)
        conn = index.connect(self.root)
        try:
            self.assertIn("etkin değil", zincir.plan(conn, ids[0])["error"])
            self.assertIn("bilinmeyen", zincir.plan(conn, "yok-boyle-kayit")["error"])
        finally:
            conn.close()

    def test_lesson_mapping_and_user_record_preserved(self):
        # Kullanıcı dersi: metin/alıntı birebir kopyalanır, kullanıcının sözü kalır (S-98 `konu ata` gibi).
        ids, prev = [], None
        for i in range(5):
            d = draft(f"Ders sürüm {i} dersx{i}", kind="lesson", extra={"pattern": "p", "why_wrong": "w"},
                      source={"type": "user", "ref": f"u:{i}", "quote": f"Ders sürüm {i} dersx{i}"})
            if prev:
                d.supersedes = [prev]
            (r,) = self.w(d, now=_t(i))
            self.assertEqual(r.status, "written", r.reason)
            prev = r.id
            ids.append(r.id)
        self.assertEqual(self.gece(), [ids[-1]])
        conn = index.connect(self.root)
        try:
            (new,) = [n for n, s in index.validity(conn).items() if s == "active"]
        finally:
            conn.close()
        show = self.cli("show", new, json_out=True)
        self.assertEqual(show["meta"]["authored_by"], "user")
        self.assertEqual(show["meta"]["pattern"], "p")

    def test_keyed_timeline_still_exempt(self):
        for i in range(8):
            self.w(draft(f"Sürüm 0.{i}.", entity="motor", attribute="surum", source={"type": "tool", "ref": f"t:{i}"}),
                   now=_t(i))
        self.assertEqual(self.warn(), [])
        conn = index.connect(self.root)
        try:
            self.assertEqual(zincir.chains(conn)["deep"], [])
        finally:
            conn.close()

    def test_keyed_timeline_merge_says_why(self):
        prev = None
        for i in range(6):
            d = draft(f"Kapı kodu {i} kodx{i}", entity="kapi", attribute="kod", source={"type": "tool", "ref": f"k:{i}"})
            if prev:
                d.supersedes = [prev]
            (r,) = self.w(d, now=_t(i))
            prev = r.id
        conn = index.connect(self.root)
        try:
            err = zincir.plan(conn, prev)["error"]
        finally:
            conn.close()
        self.assertIn("zaman çizgisi", err)
        self.assertNotIn("hiçbir kaydı", err)

    def test_list_reports_deep_heads(self):
        ids = self.chain(6)
        self.chain(2, word="kisa")
        conn = index.connect(self.root)
        try:
            out = zincir.chains(conn)
        finally:
            conn.close()
        self.assertEqual([d["id"] for d in out["deep"]], [ids[-1]])
        self.assertEqual(out["deep"][0]["members"], 5)

    def test_night_run_merges(self):
        from bellek import night
        ids = self.chain(6)
        summary = night.run(self.root, _t(55))
        self.assertEqual(summary["zincir"], [ids[-1]])
