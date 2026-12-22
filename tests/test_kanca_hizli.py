"""S-188: kanca yalnız gereken modülleri yükler; modül yüklenemezse kapı D7 kuralıyla karar verir.

Süre ölçülmez (makineye göre değişir): her olay için YÜKLENMEMESİ gereken modüller denetlenir.
"""

from __future__ import annotations

import ast
import json
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from bellek import cli
from bellek.hosts import hook, install, kanca

from .helpers import CLEAN_ENV, VaultCase

NODE = shutil.which("node")
MOTOR = Path(__file__).resolve().parents[1]
JS = MOTOR / "bellek/hosts/opencode_plugin.js"
# Olağan yoldan (Codex/agy önyüklemesi gibi) girer; yalnız gerçekten çalıştırılmış modülleri yazar.
YUKLENEN = """
import sys
from types import ModuleType
sys.path.insert(0, sys.argv[1])
from bellek import cli
kod = cli.main(sys.argv[2:])
print("\\n@@" + " ".join(sorted(k for k, m in sys.modules.items() if type(m) is ModuleType)))
raise SystemExit(kod)
"""
# Temiz süreçte, adlar kaynağında yamalıyken ilk komutu çalıştırır; yama bitince motorda kalan sahte adları yazar.
# İlk tur yalnız `context`'i yamalar: öteki komut modülleri ilk kez o sırada yüklenir.
SIZINTI = """
import importlib, sys
from unittest import mock
sys.path.insert(0, sys.argv[1])
from bellek import cli
atla = {"build_parser", "_tum_yardim"}  # ayrıştırıcının kendisi: sahtesiyle komut çalışmaz
def tur(moduller):
    yamalar, asil = [], {}
    for ad, (modul, oz) in cli._NEREDE.items():
        m = importlib.import_module("bellek." + modul) if modul in moduller else None
        if m is not None and oz and ad not in atla and callable(getattr(m, oz)) and not isinstance(getattr(m, oz), type):
            asil[ad] = getattr(m, oz)
            yamalar.append(mock.patch.object(m, oz))
    for y in yamalar:
        y.start()
    try:
        cli.main(["status", "--vault", sys.argv[2]])
        for ad in asil:
            getattr(cli, ad)
    finally:
        for y in yamalar:
            y.stop()
    for ad, deger in asil.items():
        if getattr(cli, ad) is not deger:
            print("@@cli." + ad)
    for modul, m in list(sys.modules.items()):
        if modul.split(".")[0] == "bellek":
            for ad, deger in list(vars(m).items()):
                if isinstance(deger, mock.NonCallableMock):
                    print("@@" + modul + "." + ad)
    print("@@yamalanan", len(asil))
tur({"commands.context"})
tur({modul for modul, _ in cli._NEREDE.values()})
"""
# Hiçbir kancanın beklememesi gerekenler: komut katmanı ve süreç dışı işler.
HER_ZAMAN = {"commands", "agents", "devret", "backup", "gizlilik"}
SORGU = {"index", "recall", "retrieval", "inject", "vektor", "schema"}
BAKIM = {"night", "doctor", "senkron", "guncelleme", "openchamber", "ekler", "isler"}
KAPI = SORGU | BAKIM | {"vcs", "views", "projects", "kasa", "sqlite3"}


class YuklenenModuller(VaultCase):
    def yuklenen(self, olay: str, **yuk) -> set[str]:
        yuk = {"hook_event_name": olay, "session_id": "yuk", "cwd": str(self.tmp), **yuk}
        r = subprocess.run([sys.executable, "-c", YUKLENEN, str(MOTOR), "hook", "--host", "claude", "--vault", str(self.root)],
                           input=json.dumps(yuk), capture_output=True, text=True, timeout=60, env=CLEAN_ENV)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return set(r.stdout.rsplit("@@", 1)[1].split())

    def test_events_do_not_load_unneeded_modules(self):
        dis = {"tool_name": "Edit", "tool_input": {"file_path": str(self.tmp / "x.py")}}
        ic = {"tool_name": "Edit", "tool_input": {"file_path": str(self.root / "notes/x.md")}}
        olaylar = [
            ("PreToolUse", {"tool_name": "Bash", "tool_input": {"command": "ls"}}, KAPI),
            ("PreToolUse", dis, KAPI),
            ("PreToolUse", ic, KAPI),
            ("PostToolUse", dis, {"recall", "retrieval", "inject", "vektor", "shellgate"} | BAKIM),
            ("UserPromptSubmit", {"prompt": "sunucu portu nedir"}, {"shellgate"} | BAKIM - {"guncelleme"}),
            ("SessionStart", {}, {"shellgate", "doctor"}),
            ("PreCompact", {}, {"recall", "retrieval", "shellgate"} | BAKIM),
            ("Stop", {}, {"recall", "retrieval", "inject", "shellgate", "night"}),
            ("SessionEnd", {}, {"recall", "retrieval", "inject", "shellgate", "night", "doctor"}),
        ]
        for olay, yuk, yasak in olaylar:
            with self.subTest(olay=olay, arac=yuk.get("tool_name"), hedef=str(yuk.get("tool_input"))):
                var = self.yuklenen(olay, **yuk)
                self.assertIn("bellek.hosts.hook", var, "olay gerçekten işlenmeli")
                fazla = {m for m in var for y in yasak | HER_ZAMAN
                         if m == y or m == f"bellek.{y}" or m.startswith(f"bellek.{y}.")}
                self.assertEqual(fazla, set())

    def test_entry_files_import_no_engine_module_at_top(self):
        for yol in ("bellek/cli.py", "bellek/hosts/kanca.py", "bellek/hosts/__init__.py", "bellek/__init__.py"):
            for d in ast.parse((MOTOR / yol).read_text(encoding="utf-8")).body:
                with self.subTest(yol=yol, satir=getattr(d, "lineno", 0)):
                    self.assertFalse(isinstance(d, ast.ImportFrom) and (d.level or (d.module or "").startswith("bellek")))


class EskiAdlar(unittest.TestCase):
    def test_every_exported_name_resolves(self):
        for ad in cli._NEREDE:
            with self.subTest(ad=ad):
                self.assertIsNotNone(getattr(cli, ad))
                self.assertIn(ad, dir(cli))
        with self.assertRaises(AttributeError):
            cli.boyle_bir_ad_yok

    def test_patched_name_does_not_stick(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, "-c", SIZINTI, str(MOTOR), d], capture_output=True, text=True, encoding="utf-8",
                               timeout=60, env={**CLEAN_ENV, "PYTHONIOENCODING": "utf-8"})
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        satir = [x[2:] for x in r.stdout.splitlines() if x.startswith("@@")]
        sayi = [int(x.split()[1]) for x in satir if x.startswith("yamalanan ")]
        self.assertEqual([x for x in satir if not x.startswith("yamalanan ")], [], "yama bitti, sahte ad kaldı")
        self.assertEqual(len(sayi), 2)
        self.assertGreater(min(sayi), 5, "yamalanan ad yoksa test bir şey ölçmez")

    def test_hook_module_keeps_moved_names(self):
        for ad in ("main", "build_parser", "fail_closed", "edit_targets", "is_write_tool", "utcnow", "HOSTS", "PATH_KEYS"):
            self.assertIs(getattr(hook, ad), getattr(kanca, ad), ad)


class BozukMotor(VaultCase):
    """Bir modül bozulursa vault düzenlemesi RET alır; kabuk ve vault dışı açık kalır (onarım yolu)."""

    def setUp(self):
        super().setUp()
        self.motor = self.tmp / "motor"
        for d in ("bellek", "bin"):
            shutil.copytree(MOTOR / d, self.motor / d, ignore=shutil.ignore_patterns("__pycache__"))

    def boz(self, ad: str, icerik: str = "bu python değil (\n"):
        p = self.motor / "bellek" / ad
        eski = p.read_bytes()
        p.write_text(icerik, encoding="utf-8", newline="")
        return lambda: p.write_bytes(eski)

    def karar(self, host: str, arac: str, girdi: dict) -> bool:
        """True: RET."""
        if host == "agy":
            ad = {"Edit": "write_to_file", "Bash": "run_command"}[arac]
            g = {"TargetFile": girdi["file_path"]} if arac == "Edit" else {"CommandLine": girdi["command"], "Cwd": str(self.tmp)}
            yuk = {"hookEventName": "PreToolUse", "conversationId": "b", "toolCall": {"name": ad, "args": g}}
        else:
            yuk = {"hook_event_name": "PreToolUse", "session_id": "b", "cwd": str(self.tmp), "tool_name": arac, "tool_input": girdi}
        r = subprocess.run([sys.executable, str(self.motor / "bin/bellek"), "hook", "--host", host, "--vault", str(self.root)],
                           input=json.dumps(yuk), capture_output=True, text=True, timeout=60, env=CLEAN_ENV)
        self.assertEqual(r.returncode, 0, r.stderr[-800:])
        return '"deny"' in r.stdout

    def test_broken_module_denies_vault_edit_only(self):
        ic, dis = {"file_path": str(self.root / "notes/x.md")}, {"file_path": str(self.tmp / "x.py")}
        for ad in ("_io.py", "constants.py", "audit.py", "gate.py", "secretscan.py", "session.py", "hosts/hook.py"):
            geri = self.boz(ad)
            for host in ("claude", "codex", "opencode", "agy"):
                with self.subTest(modul=ad, host=host):
                    self.assertTrue(self.karar(host, "Edit", ic), "vault düzenlemesi geçti")
                    self.assertFalse(self.karar(host, "Edit", dis), "vault dışı kilitlendi")
                    self.assertFalse(self.karar(host, "Bash", {"command": "ls"}), "kabuk kilitlendi")
            geri()

    def test_unrelated_broken_module_does_not_change_decision(self):
        self.boz("commands/commit.py")
        self.assertTrue(self.karar("claude", "Edit", {"file_path": str(self.root / "notes/x.md")}))
        self.assertFalse(self.karar("claude", "Edit", {"file_path": str(self.tmp / "x.py")}))

    def test_failed_lazy_module_raises_every_time(self):
        self.boz("audit.py", "def count(*a, **k):\n    return None\nraise RuntimeError('yarım')\n")
        kod = textwrap.dedent("""
            import sys
            sys.path.insert(0, sys.argv[1])
            from bellek.hosts import kanca
            sys.meta_path.insert(0, kanca._TembelBulucu)
            from bellek import audit
            for _ in range(2):
                try:
                    audit.count()
                    print("geçti")
                except RuntimeError as e:
                    print(e)
        """)
        r = subprocess.run([sys.executable, "-c", kod, str(self.motor)], capture_output=True, text=True, encoding="utf-8",
                           timeout=60, env={**CLEAN_ENV, "PYTHONIOENCODING": "utf-8"})
        self.assertEqual(r.stdout.split(), ["yarım", "yarım"], r.stderr[-800:])


class EklentiKurali(VaultCase):
    def test_plugin_keys_match_python(self):
        js = JS.read_text(encoding="utf-8")

        def liste(ad):
            return re.findall(r'"([^"]+)"', re.search(rf"const {ad} = \[(.*?)\]", js, re.S).group(1))
        self.assertEqual(tuple(liste("PATH_KEYS")), kanca.PATH_KEYS)
        self.assertEqual(tuple(liste("LIST_KEYS")), kanca._LIST_KEYS)
        self.assertLessEqual(set(kanca._PATCH_KEYS), set(liste("PATCH_KEYS")))

    @unittest.skipUnless(NODE, "node yok")
    def test_plugin_fails_closed_for_vault_edits_only(self):
        install.setup(self.root)
        # Üç arıza: komut yok, süreç hata koduyla çıkıyor, çıktı JSON değil. Sağlam motor karşılaştırma içindir.
        dusen, bozuk = self.tmp / "dusen.py", self.tmp / "bozuk.py"
        dusen.write_text("raise SystemExit(1)\n", encoding="utf-8", newline="")
        bozuk.write_text("print('{yarım')\n", encoding="utf-8", newline="")
        eklenti = self.root / ".opencode/plugins/bellek.js"
        metin = eklenti.read_text(encoding="utf-8")
        ic, dis = str(self.root / "notes/x.md"), str(self.tmp / "x.py")
        yama = "*** Begin Patch\n*** Update File: {}\n*** End Patch"
        cagrilar = [["edit", {"filePath": ic}, True], ["write", {"filePath": "notes/yeni/x.md"}, True],
                    ["edit", {"filePath": Path(ic).as_uri()}, True], ["edit", {}, True],
                    ["apply_patch", {"patchText": yama.format(ic)}, True], ["fs_write_file", {"path": ic}, True],
                    ["edit", {"filePath": dis}, False], ["apply_patch", {"patchText": yama.format(dis)}, False],
                    ["fs_write_file", {"path": dis}, False], ["bash", {"command": "ls"}, False], ["read", {"filePath": ic}, False]]
        satir = re.search(r"^const LAUNCHER = .*$", metin, re.M).group(0)
        for ad, yeni in (("yok", None), ("dusen", dusen), ("bozuk", bozuk)):
            with self.subTest(ariza=ad):
                p = eklenti.with_name(f"deneme-{ad}.mjs")
                p.write_text(metin if yeni is None else metin.replace(satir, f"const LAUNCHER = {json.dumps(str(yeni))}"),
                             encoding="utf-8", newline="")
                betik = self.tmp / "run.mjs"
                betik.write_text(textwrap.dedent(f"""
                    const mod = await import({json.dumps(p.as_uri())})
                    const h = await mod.default.server({{ directory: {json.dumps(str(self.root))} }})
                    const out = []
                    for (const [tool, args] of {json.dumps(cagrilar)}) {{
                      try {{ await h["tool.execute.before"]({{ tool, sessionID: "s" }}, {{ args }}); out.push("") }}
                      catch (e) {{ out.push(e.message) }}
                    }}
                    console.log(JSON.stringify(out)); process.exit(0)
                """), encoding="utf-8", newline="")
                env = {**CLEAN_ENV, "BELLEK_PYTHON": str(self.tmp / "yok") if yeni is None else sys.executable}
                r = subprocess.run([NODE, "--no-warnings", str(betik)], capture_output=True, text=True, encoding="utf-8",
                                   timeout=90, env=env)
                self.assertEqual(r.returncode, 0, r.stderr[-800:])
                for (arac, girdi, ret), ileti in zip(cagrilar, json.loads(r.stdout.strip().splitlines()[-1]), strict=True):
                    self.assertEqual("fail-closed" in ileti, ret, (arac, girdi, ileti))


if __name__ == "__main__":
    unittest.main()
