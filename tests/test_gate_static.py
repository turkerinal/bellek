"""Kapı (Ö6, Ö7), statik denetimler (Ö9, D2, D8, D12)."""

import ast
import json
import re
import unittest
from pathlib import Path

from bellek import constants as C
from bellek import gate

from .helpers import VaultCase

PKG = Path(__file__).resolve().parents[1] / "bellek"
# CLI ve konak uyarlayıcıları kabuktur. Alt paketlere taşınan kod da aynı denetimlerden geçmeli.
CORE = sorted(p for p in PKG.rglob("*.py")
              if p.relative_to(PKG).parts[0] not in {"cli.py", "__main__.py", "commands", "hosts", "edge", "ekler"})
NETWORK = {"urllib", "http", "socket", "requests", "httpx", "aiohttp", "ssl", "ftplib", "smtplib", "anthropic", "openai"}


def imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    out = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            if not node.level:
                if node.module == "bellek":
                    out.update("bellek." + a.name for a in node.names)
                out.add(node.module)
                continue
            prefix = path.relative_to(PKG).parts[:-node.level]
            modules = [node.module] if node.module else [a.name for a in node.names]
            out.update("." + ".".join((*prefix, mod)) for mod in modules)
    return out


class Gate(VaultCase):
    def test_four_axes_fail_closed_on_error(self):  # Ö6
        (self.root / "policy.json").write_text("{bozuk", encoding="utf-8", newline="")
        for axis in gate.AXES:
            d = gate.decide(self.root, axis, {"target": "x.txt"})
            self.assertFalse(d.permit, axis)

    def test_unknown_axis_and_rule(self):
        self.assertFalse(gate.decide(self.root, "teleport", {}).permit)
        pol = dict(gate.DEFAULT_POLICY, rules={**gate.DEFAULT_POLICY["rules"], "payment": "belki"})
        self.assertFalse(gate.decide_with(pol, self.root, "payment", {}).permit)

    def test_default_axes(self):
        for axis in ("external_comm", "payment", "destructive"):
            self.assertFalse(gate.decide(self.root, axis, {"target": "x"}).permit)

    def test_protected_paths(self):
        for t in ("notes/2026/11/a.md", "policy.json", "AGENTS.md", ".claude/settings.local.json", "proposals/x.md"):
            self.assertFalse(gate.decide(self.root, "policy", {"target": t}).permit, t)
        self.assertTrue(gate.decide(self.root, "policy", {"target": "scratch/x.md"}).permit)
        self.assertFalse(gate.decide(self.root, "policy", {"target": ".bellek/motor/bellek/gate.py"}).permit)
        self.assertTrue(gate.decide(self.root, "policy", {"target": ".bellek/kaynak/bellek/gate.py"}).permit,
                        "tek klasör düzeni: geliştirme deposu vault içinde düzenlenebilir")
        self.assertTrue(gate.decide(self.root, "policy", {"target": "/etc/hosts"}).permit)

    def test_replay_same_hash_same_decision(self):  # Ö7
        pol = gate.load_policy(self.root)
        h = gate.policy_sha256_of(pol)
        decisions = {gate.decide_with(pol, self.root, "policy", {"target": "notes/a.md"}) for _ in range(100)}
        self.assertEqual(len(decisions), 1)
        self.assertEqual(next(iter(decisions)).policy_sha256, h)
        pol2 = json.loads(json.dumps(pol))
        pol2["protected"].remove("notes/**")
        self.assertNotEqual(gate.policy_sha256_of(pol2), h, "politika değişirse hash değişir")


class Static(unittest.TestCase):
    # Ağ taşıyan modüller (S-61, S-67): yazma yolu bunları import ETMEZ; yalnız `sync`/`github kur`/`night --llm` çağırır.
    NETWORK_MODULES = {"github.py", "senkron.py", "llm.py", "guncelleme.py", "uzak_telegram.py"}  # S-142

    # `urllib.parse` yalnız adres metnini çözer, bağlantı açmaz: web görevinin ve hesap girişinin adres denetimi kullanır.
    ADRES_COZEN = {"web_gorev.py", "cihazgiris.py"}

    # Canlı web izleme (yalnız AF_UNIX + 127.0.0.1 yerel HTTP sunucusu; dış ağ istemcisi yok).
    WEB_IZLE_IZIN = {
        "web_canli.py": {"socket"},
        "web_izle.py": {"socket", "http.server", "http.cookies", "urllib.parse"},
    }

    def test_core_does_not_import_hosts(self):  # Ö9, D11
        for p in CORE:
            for m in imports(p):
                self.assertFalse(m.startswith(".hosts") or m.startswith("bellek.hosts"), f"{p.name} → {m}")

    # Yerel süreçler arası iletişim (S-79): POSIX'te unix soketi; Windows'ta (AF_UNIX yok) yalnız geri döngü TCP
    # (0.57.0). Ağ yasak: her TCP bind/connect `vektor.LOOPBACK` (127.0.0.1) sabitine gider; ad çözme, tüm
    # arayüzler ve URL açma yoktur.
    LOCAL_IPC_MODULES = {"vektor.py", "vektor_sunucu.py", "uzakonay.py"}  # S-139: yalnız AF_UNIX

    def test_local_ipc_is_loopback_only(self):  # D2: soket var ama ağ yok
        import re as _re
        from bellek import vektor as _v
        self.assertEqual(_v.LOOPBACK, "127.0.0.1")
        for name in self.LOCAL_IPC_MODULES:
            src = (PKG / name).read_text(encoding="utf-8")
            self.assertIn("AF_UNIX", src, name)
            for bad in ("create_connection", "urlopen", "getaddrinfo", "gethostbyname", "0.0.0.0", "INADDR_ANY",
                        "AF_INET6", "SO_REUSEADDR"):
                self.assertNotIn(bad, src, f"{name}: {bad}")
            for call in _re.findall(r"\.(?:bind|connect)\(\(([^,]+),", src):
                self.assertIn("LOOPBACK", call, f"{name}: geri döngü dışı TCP adresi: {call}")
            self.assertEqual({m.split(".")[0] for m in imports(PKG / name)} & (NETWORK - {"socket"}), set(), name)

    def test_vcredist_has_no_network_import(self):  # indirme PowerShell'de; Python tarafı ağ modülü yüklemez
        self.assertEqual({m.split(".")[0] for m in imports(PKG / "vcredist.py")} & NETWORK, set())

    def test_web_canli_izle_is_local_only(self):  # D2: yalnız AF_UNIX + 127.0.0.1 yerel sunucu
        canli_src = (PKG / "hosts" / "web_canli.py").read_text(encoding="utf-8")
        self.assertIn("AF_UNIX", canli_src)
        self.assertIn("SO_PEERCRED", canli_src)
        for bad in ("AF_INET", "AF_INET6", "0.0.0.0", "INADDR_ANY", "SO_REUSEADDR",
                    "create_connection", "urlopen", "getaddrinfo", "gethostbyname"):
            self.assertNotIn(bad, canli_src, f"web_canli.py: {bad}")

        izle_src = (PKG / "hosts" / "web_izle.py").read_text(encoding="utf-8")
        self.assertIn('LOOPBACK = "127.0.0.1"', izle_src)
        self.assertIn("allow_reuse_address = False", izle_src)
        self.assertIn("((LOOPBACK, 0),", izle_src)
        for bad in ("0.0.0.0", "INADDR_ANY", "AF_INET6", "SO_REUSEADDR",
                    "create_connection", "urlopen", "getaddrinfo", "gethostbyname",
                    "http.client", "urllib.request", "innerHTML", "outerHTML", "insertAdjacentHTML",
                    "document.write", "eval("):
            self.assertNotIn(bad, izle_src, f"web_izle.py: {bad}")

    def test_no_network_in_core(self):  # D2
        for p in CORE + sorted((PKG / "hosts").glob("*.py")):
            if p.name in self.NETWORK_MODULES or p.name in self.LOCAL_IPC_MODULES:
                continue
            izinli = self.WEB_IZLE_IZIN.get(p.name, set())
            for m in imports(p):
                if m == "urllib.parse" and p.name in self.ADRES_COZEN:
                    continue
                if m in izinli:
                    continue
                self.assertNotIn(m.split(".")[0], NETWORK, f"{p.name} ağ modülü import ediyor: {m}")

    def _write_dependencies(self):
        """Paket içi göreli ve mutlak içe aktarmaları alt paketlerde de izle."""
        graph, stack = {}, ["vault"]
        while stack:
            name = stack.pop()
            if name in graph:
                continue
            path = PKG.joinpath(*name.split(".")).with_suffix(".py")
            graph[name] = imports(path)
            for imp in graph[name]:
                if not imp.startswith((".", "bellek.")):
                    continue
                child = imp.removeprefix("bellek.").lstrip(".")
                if child and PKG.joinpath(*child.split(".")).with_suffix(".py").is_file():
                    stack.append(child)
        return graph

    def test_write_path_does_not_reach_github(self):  # D2: ağ modülü yazma yolunun dışında
        for name, deps in self._write_dependencies().items():
            for imp in deps:
                for forbidden in ("github", "senkron", "onay", "integrations"):
                    self.assertNotIn(forbidden, imp, f"{name} → {imp}")
                self.assertNotEqual("llm", imp.split(".")[-1], f"{name} → {imp}")

    def test_write_path_never_reaches_edge(self):  # D2: ağlı kenar bileşenleri yazma yolunun dışında
        graph = self._write_dependencies()
        self.assertTrue({"index", "core.layout", "core.sources", "core.provenance"} <= graph.keys(), graph.keys())
        for name, deps in graph.items():
            for imp in deps:
                self.assertNotIn("edge", imp, f"{name} → {imp}")
                self.assertNotIn(imp.split(".")[0], NETWORK, f"{name} → {imp}")

    def test_broad_except_only_with_counter_marker(self):  # D8, A1
        for p in CORE + sorted((PKG / "hosts").glob("*.py")):
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"except\s*(Exception|BaseException)?\s*(as \w+)?\s*:", line) and "except BaseException:" not in line:
                    if re.search(r"except\s*:", line) or "Exception" in line:
                        self.assertIn("noqa: BLE001", line, f"{p.name}:{n} geniş except sayaç işareti olmadan")

    def test_constants_have_reference(self):  # D12
        for k, v in C.CONSTANTS.items():
            self.assertIn(v["class"], ("BASLANGIC", "VARSAYILAN"), k)
            self.assertTrue(v["ref"] == "PROVISIONAL" or v["ref"].startswith(("fixture:", "test:")), k)

    def test_no_content_special_case(self):  # §6 Goodhart
        rx = re.compile(r"if\s+(query|q|text|prompt)\s*(==\s*['\"]|in\s*\(['\"]|\.startswith\(['\"](?!\\ufeff))")
        for p in CORE:
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                self.assertIsNone(rx.search(line), f"{p.name}:{n} içerik metnine özel durum")

    def test_write_path_never_opens_notes_for_write(self):  # D14 statik
        src = (PKG / "vault.py").read_text(encoding="utf-8")
        self.assertNotRegex(src, r"open\([^)]*['\"](w|a|r\+)['\"]")
        self.assertIn("O_EXCL", src)

    def test_audit_counter_names_defined(self):
        from bellek import audit
        bad = []
        for p in sorted(PKG.rglob("*.py")):
            tree = ast.parse(p.read_text(encoding="utf-8"), filename=str(p))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                fn = node.func
                if not (isinstance(fn, ast.Attribute) and fn.attr == "count"
                        and isinstance(fn.value, ast.Name) and fn.value.id == "audit"):
                    continue
                name_node = node.args[2] if len(node.args) >= 3 else next(
                    (kw.value for kw in node.keywords if kw.arg == "name"), None)
                if isinstance(name_node, ast.Constant) and isinstance(name_node.value, str):
                    if name_node.value not in audit.COUNTERS:
                        bad.append(f"{p.relative_to(PKG)}:{node.lineno} -> {name_node.value!r}")
        self.assertEqual(bad, [], f"tanımsız audit.count sayaçları: {bad}")


class DoctorFailOpen(VaultCase):
    def test_doctor_card_fail_open_on_corrupt_prefs(self):
        from bellek import doctor
        (self.root / "prefs.json").write_text('{\n  "mode": ', encoding="utf-8", newline="")
        rep = doctor.check(self.root, "2026-12-04T00:00:00Z")
        self.assertTrue(any("kart denetimi yapılamadı" in w for w in rep["warnings"]), rep["warnings"])


if __name__ == "__main__":
    unittest.main()
