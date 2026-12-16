"""S-111: `bellek sistem` donanım/GPU sorgusu ve tek seferlik GPU vektör değerlendirme satırı.

Tasarım:
- `bellek sistem [--json]` salt okunurdur; CPU, RAM, disk, dizüstü/pil, işletim sistemi, GPU (NVIDIA via
  nvidia-smi, yoksa /sys veya lspci), vektör durumu (off/cpu/cuda), aktif kayıt sayısı ve S-83 kıyasını basar.
- SessionStart önbellek (`.index/sistem.json`) yoksa taramayı AYRIK başlatır (kanca nvidia-smi beklemez).
- Önbellek + kurulu CPU vektör + NVIDIA GPU + henüz gösterilmemiş + prefs açık -> oturum kartında tek kısa
  İngilizce satır (bütçe içinde, en düşük öncelik, yer yoksa düşer ve sayılır, kuralları/tercihleri itmez).
- İlk gösterimden sonra `.index/sistem.json` içinde işaretlenir; `bellek sistem --yeniden` yeniden tarar ve kurar.
- Tur başı bağlam (`UserPromptSubmit`) bu satırı asla almaz.
- Testlerde gerçek `nvidia-smi` asla çağrılmaz.
"""

import contextlib
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bellek import audit, cli, constants as C, inject, sistem, vektor, views
from bellek.hosts import hook

from .helpers import NOW, VaultCase, draft, fake_cli

TR = re.compile("[ğüşıöçĞÜŞİÖÇ]")
REAL_GIT = shutil.which("git")


def _fake_nvidia_smi(bindir: Path, *, rows: list[str] | None = None, cuda: str = "12.8",
                     rc: int = 0, sleep_s: float = 0.0, header_rc: int = 0) -> Path:
    rows = rows if rows is not None else ["NVIDIA GeForce RTX 3050 Laptop GPU, 4096 MiB, 312 MiB, 570.124.04"]
    body = (
        "import sys, time\n"
        f"if {sleep_s!r} > 0: time.sleep({sleep_s!r})\n"
        "args = sys.argv[1:]\n"
        "if any(a.startswith('--query-gpu=') for a in args):\n"
        f"    if {rc!r} != 0:\n"
        "        sys.stderr.write('NVIDIA-SMI failed\\n')\n"
        f"        sys.exit({rc!r})\n"
        f"    for r in {rows!r}:\n"
        "        print(r)\n"
        "    sys.exit(0)\n"
        f"if {header_rc!r} != 0:\n"
        f"    sys.exit({header_rc!r})\n"
        f"print('| NVIDIA-SMI 570.124.04   Driver Version: 570.124.04   CUDA Version: {cuda}     |')\n"
    )
    return fake_cli(bindir, "nvidia-smi", "", body)


def _fake_lspci(bindir: Path, lines: list[str]) -> Path:
    body = (
        f"for ln in {lines!r}:\n"
        "    print(ln)\n"
    )
    return fake_cli(bindir, "lspci", "", body)


def _fake_sys(base: Path, *, battery: bool = False, device_battery_only: bool = False,
              drm_cards: list[tuple[str, str, str, str]] | None = None) -> Path:
    ps = base / "class" / "power_supply"
    ps.mkdir(parents=True, exist_ok=True)
    if battery:
        b = ps / "BAT0"
        b.mkdir()
        (b / "type").write_text("Battery\n", encoding="utf-8", newline="")
    elif device_battery_only:
        b = ps / "hidpp_battery_0"
        b.mkdir()
        (b / "type").write_text("Battery\n", encoding="utf-8", newline="")
        (b / "scope").write_text("Device\n", encoding="utf-8", newline="")
        ac = ps / "AC"
        ac.mkdir()
        (ac / "type").write_text("Mains\n", encoding="utf-8", newline="")
    if drm_cards:
        drm = base / "class" / "drm"
        drm.mkdir(parents=True, exist_ok=True)
        for card, vendor, device, driver in drm_cards:
            dev = drm / card / "device"
            dev.mkdir(parents=True, exist_ok=True)
            (dev / "vendor").write_text(vendor + "\n", encoding="utf-8", newline="")
            (dev / "device").write_text(device + "\n", encoding="utf-8", newline="")
            if driver:
                (dev / "uevent").write_text(f"DRIVER={driver}\nPCI_SLOT_NAME=0000:00:02.0\n", encoding="utf-8", newline="")
    return base


def _fake_proc(base: Path, *, cpu_model: str = "Test CPU 12-Core", total_kb: int = 16 * 1024 * 1024,
               avail_kb: int = 8 * 1024 * 1024) -> Path:
    base.mkdir(parents=True, exist_ok=True)
    (base / "cpuinfo").write_text(
        f"processor\t: 0\nmodel name\t: {cpu_model}\n\nprocessor\t: 1\nmodel name\t: {cpu_model}\n",
        encoding="utf-8", newline=""
    )
    (base / "meminfo").write_text(
        f"MemTotal:       {total_kb} kB\nMemFree:        2097152 kB\nMemAvailable:   {avail_kb} kB\n",
        encoding="utf-8", newline=""
    )
    return base


class SistemBase(VaultCase):
    def setUp(self):
        super().setUp()
        self.cfg_home = self.tmp / "xdg-cfg"
        self.data_home = self.tmp / "xdg-data"
        self.cache_home = self.tmp / "xdg-cache"
        self.bindir = self.tmp / "fakebin"
        self.bindir.mkdir(parents=True)
        if REAL_GIT and sys.platform != "win32":
            (self.bindir / "git").symlink_to(REAL_GIT)
        path_val = (f"{self.bindir}{os.pathsep}{os.path.dirname(REAL_GIT)}"
                    if (sys.platform == "win32" and REAL_GIT) else str(self.bindir))
        self._env = mock.patch.dict(os.environ, {
            "XDG_CONFIG_HOME": str(self.cfg_home),
            "XDG_DATA_HOME": str(self.data_home),
            "XDG_CACHE_HOME": str(self.cache_home),
            "PATH": path_val,
            "BELLEK_SISTEM": "",
        })
        self._env.start()
        self.addCleanup(self._env.stop)

    def _install_fake_vektor(self, device: str = "cpu") -> None:
        vpy = self.data_home / "bellek" / "vektor" / "venv" / "bin" / "python"
        vpy.parent.mkdir(parents=True, exist_ok=True)
        vpy.write_text("#!/bin/sh\n", encoding="utf-8", newline="")
        mc = self.cache_home / "bellek" / "vektor-model"
        mc.mkdir(parents=True, exist_ok=True)
        (mc / "model_q4.onnx").write_bytes(b"ok")
        cp = vektor.config_path()
        cp.parent.mkdir(parents=True, exist_ok=True)
        cp.write_text(json.dumps({
            "enabled": True,
            "python": str(vpy),
            "model": vektor.MODEL_ID,
            "device": device,
            "installed": NOW,
        }), encoding="utf-8", newline="")

    def _write_cache(self, *, nvidia: bool = True, name: str = "NVIDIA GeForce RTX 3050 Laptop GPU",
                     vram: str = "4096 MiB", vram_mb: int = 4096, shown: bool = False) -> Path:
        gpus = [{
            "vendor": "nvidia",
            "name": name,
            "memory_total": vram,
            "memory_used": "312 MiB",
            "memory_total_mb": vram_mb,
            "memory_used_mb": 312,
            "memory_free_mb": max(0, vram_mb - 312),
            "driver_version": "570.124.04",
            "cuda_version": "12.8",
            "usable_for_vector": True,
        }] if nvidia else [{
            "vendor": "intel",
            "name": "Intel Integrated Graphics",
            "usable_for_vector": False,
            "note": "not usable for bellek GPU vector (needs NVIDIA CUDA)",
        }]
        data = {
            "ts": NOW,
            "os": {"system": "Linux", "release": "6.12", "machine": "x86_64", "distro": "TestLinux"},
            "cpu": {"model": "Test CPU", "cores": 8},
            "ram": {"total_mb": 16384, "available_mb": 8192, "total_gb": 16.0, "available_gb": 8.0},
            "disk": {"free_gb": 100.0, "total_gb": 500.0, "free_mb": 102400, "total_mb": 512000},
            "laptop": True,
            "gpus": gpus,
            "nvidia_present": nvidia,
            "not_gosterildi": shown,
        }
        return sistem.write_cache(self.root, data)


class ProbeTest(SistemBase):
    def test_probe_with_fake_nvidia_smi_and_laptop_sys(self):
        _fake_nvidia_smi(self.bindir)
        sys_root = _fake_sys(self.tmp / "sys", battery=True)
        proc_root = _fake_proc(self.tmp / "proc", cpu_model="Example Ryzen 7", total_kb=16777216, avail_kb=10485760)
        self._install_fake_vektor("cpu")
        self.w(draft("Birinci kayıt."), draft("İkinci kayıt."))

        info = sistem.probe(self.root, now=NOW, sys_root=sys_root, proc_root=proc_root)
        self.assertEqual(info["cpu"]["model"], "Example Ryzen 7")
        self.assertIsInstance(info["cpu"]["cores"], int)
        self.assertEqual(info["ram"]["total_mb"], 16384)
        self.assertEqual(info["ram"]["available_mb"], 10240)
        self.assertIsInstance(info["disk"]["free_gb"], float)
        self.assertGreater(info["disk"]["free_gb"], 0)
        self.assertIs(info["laptop"], True)
        self.assertTrue(info["nvidia_present"])
        self.assertEqual(len(info["gpus"]), 1)
        gpu = info["gpus"][0]
        self.assertEqual(gpu["vendor"], "nvidia")
        self.assertEqual(gpu["name"], "NVIDIA GeForce RTX 3050 Laptop GPU")
        self.assertEqual(gpu["memory_total"], "4096 MiB")
        self.assertEqual(gpu["memory_used"], "312 MiB")
        self.assertEqual(gpu["memory_total_mb"], 4096)
        self.assertEqual(gpu["memory_used_mb"], 312)
        self.assertEqual(gpu["driver_version"], "570.124.04")
        self.assertEqual(gpu["cuda_version"], "12.8")
        self.assertIs(gpu["usable_for_vector"], True)
        self.assertEqual(info["vector"]["state"], "cpu")
        self.assertEqual(info["vault"]["active_records"], 2)
        ref = info["s83_reference"]
        self.assertEqual(ref["query_ms_p50"], {"cpu": 16, "cuda": 13})
        self.assertEqual(ref["cpu_time_ms_per_query"]["cpu"], 72)
        self.assertEqual(ref["cpu_time_ms_per_query"]["cuda"], 11)
        self.assertEqual(ref["reembed_s"], {"cpu": 19.0, "cuda": 4.7})
        self.assertEqual(ref["vram_mb"]["cuda"], 350)
        # Salt okunur probe önbellek dosyası yazmaz.
        self.assertFalse((self.root / sistem.CACHE_REL).exists())

    def test_probe_desktop_ignores_peripheral_device_battery(self):
        sys_root = _fake_sys(self.tmp / "sys-desk", device_battery_only=True)
        proc_root = _fake_proc(self.tmp / "proc-desk")
        info = sistem.probe(self.root, now=NOW, sys_root=sys_root, proc_root=proc_root)
        self.assertIs(info["laptop"], False)

    def test_probe_missing_nvidia_smi_falls_back_to_sys_drm_marked_unusable(self):
        sys_root = _fake_sys(
            self.tmp / "sys-igpu",
            battery=False,
            drm_cards=[("card0", "0x8086", "0x46a6", "i915")],
        )
        proc_root = _fake_proc(self.tmp / "proc-igpu")
        info = sistem.probe(self.root, now=NOW, sys_root=sys_root, proc_root=proc_root)
        self.assertFalse(info["nvidia_present"])
        self.assertEqual(len(info["gpus"]), 1)
        gpu = info["gpus"][0]
        self.assertIs(gpu["usable_for_vector"], False)
        self.assertEqual(gpu["note"], sistem.NON_NVIDIA_NOTE)
        self.assertIn("not usable for bellek GPU vector (needs NVIDIA CUDA)", gpu["note"])
        self.assertEqual(info["vector"]["state"], "off")

    def test_probe_missing_nvidia_smi_falls_back_to_fake_lspci(self):
        _fake_lspci(self.bindir, [
            "00:00.0 Host bridge: Example Chipset",
            "03:00.0 VGA compatible controller: Advanced Micro Devices, Inc. [AMD/ATI] Radeon RX 7600",
        ])
        sys_root = self.tmp / "sys-empty"
        sys_root.mkdir()
        proc_root = _fake_proc(self.tmp / "proc-amd")
        info = sistem.probe(self.root, now=NOW, sys_root=sys_root, proc_root=proc_root)
        self.assertFalse(info["nvidia_present"])
        self.assertEqual(len(info["gpus"]), 1)
        self.assertIn("Radeon RX 7600", info["gpus"][0]["name"])
        self.assertIs(info["gpus"][0]["usable_for_vector"], False)
        self.assertIn("not usable for bellek GPU vector (needs NVIDIA CUDA)", info["gpus"][0]["note"])

    def test_probe_fail_open_on_nvidia_error_timeout_and_missing_proc_sys(self):
        _fake_nvidia_smi(self.bindir, rc=1)
        missing = self.tmp / "does-not-exist"
        info = sistem.probe(self.root, now=NOW, sys_root=missing, proc_root=missing)
        self.assertFalse(info["nvidia_present"])
        self.assertEqual(info["gpus"], [])
        self.assertEqual(info["laptop"], "unknown")
        # nvidia-smi zaman aşımı (kısa timeout ile test: gerçek 5 sn beklemez)
        _fake_nvidia_smi(self.bindir, sleep_s=2.0)
        with mock.patch.object(sistem, "NVIDIA_SMI_TIMEOUT", 0.1):
            t0 = time.monotonic()
            info2 = sistem.probe(self.root, now=NOW, sys_root=missing, proc_root=missing)
            if os.name != "nt":  # Windows: sahte .cmd'nin torunu boruyu tutar; süreç ağacı öldürme henüz yok
                self.assertLess(time.monotonic() - t0, 1.5)
        self.assertFalse(info2["nvidia_present"])
        self.assertEqual(info2["gpus"], [])

    def test_probe_non_linux_reports_unknown_fields_without_raising(self):
        missing = self.tmp / "missing-fs"
        with mock.patch("platform.system", return_value="Darwin"), \
                mock.patch("platform.processor", return_value=""), \
                mock.patch("os.sysconf", side_effect=ValueError("no sysconf"), create=True):
            info = sistem.probe(self.root, now=NOW, sys_root=missing, proc_root=missing)
        self.assertEqual(info["os"]["system"], "Darwin")
        self.assertEqual(info["cpu"]["model"], "unknown")
        self.assertEqual(info["ram"]["total_mb"], "unknown")
        self.assertEqual(info["ram"]["available_mb"], "unknown")
        self.assertEqual(info["laptop"], "unknown")
        self.assertEqual(info["gpus"], [])


class DetachedTriggerTest(SistemBase):
    def setUp(self):
        super().setUp()
        # 0.95.0: otomatik senkron varsayılan açık; bu testler yalnız sistem taramasının ayrık tetiğini sayar.
        from bellek import senkron
        p = mock.patch.object(senkron, "otomatik_etkin", return_value=False)
        p.start()
        self.addCleanup(p.stop)

    def test_session_start_spawns_detached_once_when_no_cache_and_never_blocks(self):
        calls = []

        class FakeProc:
            pid = 4242

        def fake_popen(cmd, **kw):
            calls.append((cmd, kw))
            return FakeProc()

        with mock.patch.object(sistem, "probe", side_effect=AssertionError("kanca doğrudan probe çağırmamalı")), \
                mock.patch("subprocess.Popen", side_effect=fake_popen):
            out = hook.handle("claude", self.root, {"hook_event_name": "SessionStart", "session_id": "s1"}, None, NOW)
            # Aynı aralıkta ikinci SessionStart ikinci kez başlatmaz.
            hook.handle("claude", self.root, {"hook_event_name": "SessionStart", "session_id": "s2"}, None, NOW)

        self.assertIn("additionalContext", out)
        self.assertEqual(len(calls), 1, f"tam bir kez ayrık başlamalı: {calls}")
        cmd, kw = calls[0]
        self.assertIn("sistem", cmd)
        self.assertIn("--tara", cmd)
        self.assertIn("--vault", cmd)
        self.assertTrue(kw.get("start_new_session"))
        self.assertTrue(kw.get("close_fds"))

    def test_session_start_does_not_spawn_when_cache_exists_or_prefs_off(self):
        calls = []
        self._write_cache(nvidia=True, shown=True)
        with mock.patch("subprocess.Popen", side_effect=lambda *a, **kw: calls.append((a, kw))):
            hook.handle("claude", self.root, {"hook_event_name": "SessionStart", "session_id": "s1"}, None, NOW)
        self.assertEqual(calls, [])

        # Önbellek yok ama prefs sistem_kontrol=false -> yine başlatmaz.
        (self.root / sistem.CACHE_REL).unlink()
        views.save_prefs(self.root, sistem_kontrol=False)
        with mock.patch("subprocess.Popen", side_effect=lambda *a, **kw: calls.append((a, kw))):
            hook.handle("claude", self.root, {"hook_event_name": "SessionStart", "session_id": "s2"}, None, NOW)
        self.assertEqual(calls, [])


class CardLineTest(SistemBase):
    def test_appears_once_with_cache_cpu_vector_and_nvidia_then_marked_shown(self):
        self._install_fake_vektor("cpu")
        self._write_cache(nvidia=True, name="NVIDIA GeForce RTX 3050 Laptop GPU", vram="4096 MiB", vram_mb=4096)

        card1 = inject.build_card(self.root, "global", now=NOW, mark_system_shown=True)
        self.assertIn("System check (once):", card1.text)
        self.assertIn("NVIDIA GeForce RTX 3050 Laptop GPU", card1.text)
        self.assertIn("4096 MiB", card1.text)
        self.assertIn("./bellek sistem", card1.text)
        self.assertIn("docs/vector-search.md", card1.text)
        self.assertIn("./bellek vektor kur --gpu", card1.text)
        self.assertEqual(TR.findall(card1.system_note), [])
        self.assertNotIn("NVIDIA NVIDIA", card1.system_note)
        self.assertFalse(card1.system_note_omitted)
        # Kart dökümü (S-88) toplamı hâlâ kart uzunluğuna birebir eşit olmalı.
        b = inject.breakdown(card1)
        self.assertEqual(
            b["header"] + b["headings"] + b["prefix"] + b["item_text"] + b["more_lines"] + b["separators"],
            b["total"],
        )
        self.assertEqual(b["total"], len(card1.text))

        # Önbellek artık gösterildi işaretli; ikinci kartta tekrarlamaz.
        cached = json.loads((self.root / sistem.CACHE_REL).read_text(encoding="utf-8"))
        self.assertIs(cached["not_gosterildi"], True)
        card2 = inject.build_card(self.root, "global", now=NOW, mark_system_shown=True)
        self.assertNotIn("System check (once):", card2.text)
        self.assertEqual(card2.system_note, "")
        self.assertFalse(card2.system_note_omitted)

    def test_absent_when_cuda_vector_no_gpu_vector_off_or_prefs_off(self):
        # 1) Vektör zaten CUDA
        self._install_fake_vektor("cuda")
        self._write_cache(nvidia=True)
        self.assertNotIn("System check (once):", inject.build_card(self.root, "global", now=NOW).text)

        # 2) NVIDIA GPU yok (yalnız Intel)
        self._install_fake_vektor("cpu")
        self._write_cache(nvidia=False)
        self.assertNotIn("System check (once):", inject.build_card(self.root, "global", now=NOW).text)

        # 3) Vektör kurulu değil (vektor.json silindi)
        vektor.config_path().unlink()
        self._write_cache(nvidia=True)
        self.assertNotIn("System check (once):", inject.build_card(self.root, "global", now=NOW).text)

        # 4) prefs sistem_kontrol=false
        self._install_fake_vektor("cpu")
        self._write_cache(nvidia=True)
        views.save_prefs(self.root, sistem_kontrol=False)
        self.assertNotIn("System check (once):", inject.build_card(self.root, "global", now=NOW).text)

    def test_yeniden_reprobes_and_rearms_note(self):
        self._install_fake_vektor("cpu")
        self._write_cache(nvidia=True, shown=True)
        self.assertNotIn("System check (once):", inject.build_card(self.root, "global", now=NOW).text)

        _fake_nvidia_smi(self.bindir, rows=["NVIDIA RTX 4070, 12288 MiB, 500 MiB, 570.10"])
        sys_root = _fake_sys(self.tmp / "sys-rearm", battery=False)
        proc_root = _fake_proc(self.tmp / "proc-rearm")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sistem, "SYS_ROOT", sys_root), \
                mock.patch.object(sistem, "PROC_ROOT", proc_root), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["sistem", "--yeniden", "--vault", str(self.root), "--json"])
        self.assertEqual(rc, 0, err.getvalue())
        data = json.loads(out.getvalue())
        self.assertEqual(data["gpus"][0]["name"], "NVIDIA RTX 4070")

        cached = json.loads((self.root / sistem.CACHE_REL).read_text(encoding="utf-8"))
        self.assertIs(cached["not_gosterildi"], False)

        text1, _ = inject.session_context(self.root, "global", now=NOW, session="rearm-1", turn_id="t1")
        self.assertIn("System check (once):", text1)
        self.assertIn("NVIDIA RTX 4070", text1)
        self.assertIn("12288 MiB", text1)
        # Gösterildikten sonra yine tek seferlik.
        text2, _ = inject.session_context(self.root, "global", now=NOW, session="rearm-2", turn_id="t2")
        self.assertNotIn("System check (once):", text2)

    def test_budget_full_drops_system_note_counts_omitted_and_keeps_rules(self):
        for i in range(45):
            self.w(
                draft(f"Tercih {i}: " + "uzun tercih kuralı " * 8, kind="preference"),
                now=f"2026-01-{(i % 28) + 1:02d}T{i // 28:02d}:00:00Z",
            )
        for i in range(30):
            self.w(
                draft(f"Ders {i}: " + "uzun kural metni " * 8, kind="lesson",
                      extra={"pattern": "p", "why_wrong": "w"}),
                now=f"2026-02-{(i % 28) + 1:02d}T{i // 28:02d}:00:00Z",
            )
        base = inject.build_card(self.root, "global", now=NOW)
        base_ids = [nid for nid, _ in base.items]
        self.assertGreater(base.omitted_budget, 0)

        self._install_fake_vektor("cpu")
        self._write_cache(nvidia=True)

        before = len(audit.read_counters(self.root))
        full = inject.build_card(self.root, "global", now=NOW, mark_system_shown=True)
        self.assertLessEqual(len(full.text), C.get("card_budget_chars"))
        self.assertNotIn("System check (once):", full.text)
        self.assertEqual(full.system_note, "")
        self.assertTrue(full.system_note_omitted)
        self.assertEqual([nid for nid, _ in full.items], base_ids, "sistem notu hiçbir kural/tercihi itmemeli")
        new = audit.read_counters(self.root)[before:]
        self.assertTrue(
            any(c["name"] == "omitted_total" and c["labels"].get("where") == "card:sistem" for c in new),
            f"düşen sistem satırı omitted_total ile sayılmalı: {new}",
        )
        # Bütçeden düştü = gösterilmedi: hâlâ gösterilmemiş kalmalı.
        cached = json.loads((self.root / sistem.CACHE_REL).read_text(encoding="utf-8"))
        self.assertIs(cached["not_gosterildi"], False)

        # Bol bütçede görünür ve o zaman işaretlenir.
        roomy = inject.build_card(self.root, "global", budget=40000, now=NOW, mark_system_shown=True)
        self.assertIn("System check (once):", roomy.text)
        self.assertFalse(roomy.system_note_omitted)
        self.assertIs(json.loads((self.root / sistem.CACHE_REL).read_text(encoding="utf-8"))["not_gosterildi"], True)

    def test_never_appears_in_user_prompt_submit(self):
        self._install_fake_vektor("cpu")
        self._write_cache(nvidia=True)
        self.w(draft("Kuvars gözlemevi portu 4444 olarak seçildi.", kind="fact"))

        turn = json.loads(hook.handle(
            "claude", self.root,
            {"hook_event_name": "UserPromptSubmit", "session_id": "s-tur",
             "prompt": "Kuvars gözlemevi portu kaçtı?"},
            None, NOW,
        ))
        self.assertNotIn("System check (once):", json.dumps(turn, ensure_ascii=False))
        # Tur bağlamı notu tüketmemeli.
        cached = json.loads((self.root / sistem.CACHE_REL).read_text(encoding="utf-8"))
        self.assertIs(cached["not_gosterildi"], False)

    def test_corrupt_cache_is_fail_open_and_counted(self):
        self._install_fake_vektor("cpu")
        p = self.root / sistem.CACHE_REL
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{bozuk json", encoding="utf-8", newline="")
        before = len(audit.read_counters(self.root))
        card = inject.build_card(self.root, "global", now=NOW)
        self.assertNotIn("System check (once):", card.text)
        new = audit.read_counters(self.root)[before:]
        self.assertTrue(
            any(c["name"] == "failopen_total" and c["labels"].get("where") == "card:sistem" for c in new),
            new,
        )

    def test_session_start_end_to_end_shows_once_and_git_ignores_cache(self):
        from bellek import doctor, vcs
        self._install_fake_vektor("cpu")
        self._write_cache(nvidia=True)

        # .index/sistem.json türetilmiş ve git dışıdır; doctor TAMAM kalır.
        if vcs.available():
            vcs.init(self.root, NOW)
            self.assertEqual(vcs.pending(self.root), [])
        self.assertTrue(doctor.check(self.root, NOW)["ok"])

        with mock.patch("subprocess.Popen", side_effect=AssertionError("önbellek varken spawn olmamalı")):
            s1 = json.loads(hook.handle(
                "claude", self.root,
                {"hook_event_name": "SessionStart", "session_id": "e2e-1", "source": "startup"},
                None, NOW,
            ))
            s2 = json.loads(hook.handle(
                "claude", self.root,
                {"hook_event_name": "SessionStart", "session_id": "e2e-2", "source": "startup"},
                None, NOW,
            ))
        self.assertIn("System check (once):", s1["hookSpecificOutput"]["additionalContext"])
        self.assertNotIn("System check (once):", s2["hookSpecificOutput"]["additionalContext"])

    def test_lowest_priority_dropped_before_attention_and_tasks(self):
        from bellek import frontmatter
        self._install_fake_vektor("cpu")
        self._write_cache(nvidia=True)
        # Açık öneri (Attention satırı için) + bir tercih + bir görev ekle.
        (self.root / "proposals").mkdir(parents=True, exist_ok=True)
        (self.root / "proposals" / "dup-1.md").write_text(
            frontmatter.dump({
                "id": "dup-1", "action": "merge", "targets": ["a"], "keep": "b",
                "created": NOW, "expires_at": "2099-01-01T00:00:00Z", "evidence": [], "rationale": "x",
            }, "# Öneri\n"),
            encoding="utf-8", newline=""
        )
        self.w(
            draft("Kısa yanıt tercih edilir.", kind="preference"),
            draft("Önemli görev açıklaması.", kind="task", extra={"state": "open"}),
        )
        # Dikkat satırı olmadan/olarken tam sığan bütçeyi ölç, sistem satırına yer bırakma.
        no_sys = inject.build_card(self.root, "global", budget=8400, now=NOW, mark_system_shown=False)
        self.assertIn("Attention:", no_sys.text)
        self.assertIn("System check (once):", no_sys.text)
        # Bütçeyi tam Attention + kayıtlar sığacak ama System check sığmayacak şekilde daralt.
        tight_budget = len(no_sys.text) - 20
        tight = inject.build_card(self.root, "global", budget=tight_budget, now=NOW)
        self.assertLessEqual(len(tight.text), tight_budget)
        self.assertIn("Attention:", tight.text, "Attention satırı sistem satırından yüksek öncelikli olmalı")
        self.assertNotIn("System check (once):", tight.text)
        self.assertTrue(tight.system_note_omitted)
        self.assertEqual(len(tight.items), len(no_sys.items))

    def test_mark_shown_write_error_fails_open_without_spamming(self):
        self._install_fake_vektor("cpu")
        self._write_cache(nvidia=True)
        before = len(audit.read_counters(self.root))
        with mock.patch.object(sistem, "mark_shown", side_effect=OSError("salt okunur")):
            card = inject.build_card(self.root, "global", now=NOW, mark_system_shown=True)
        self.assertNotIn("System check (once):", card.text)
        self.assertEqual(card.system_note, "")
        new = audit.read_counters(self.root)[before:]
        self.assertTrue(
            any(c["name"] == "failopen_total" and c["labels"].get("where") == "card:sistem" for c in new),
            new,
        )

    def test_env_off_disables_spawn_and_card_note_but_not_explicit_cli(self):
        self._install_fake_vektor("cpu")
        self._write_cache(nvidia=True)
        with mock.patch.dict(os.environ, {"BELLEK_SISTEM": "0"}):
            self.assertNotIn("System check (once):", inject.build_card(self.root, "global", now=NOW).text)
            (self.root / sistem.CACHE_REL).unlink()
            self.assertFalse(sistem.spawn_probe(self.root, NOW)["tetiklendi"])

            _fake_nvidia_smi(self.bindir)
            sys_root = _fake_sys(self.tmp / "sys-env", battery=False)
            proc_root = _fake_proc(self.tmp / "proc-env")
            out = io.StringIO()
            with mock.patch.object(sistem, "SYS_ROOT", sys_root), \
                    mock.patch.object(sistem, "PROC_ROOT", proc_root), \
                    contextlib.redirect_stdout(out):
                rc = cli.main(["sistem", "--vault", str(self.root), "--json"])
            self.assertEqual(rc, 0)
            self.assertTrue(json.loads(out.getvalue())["nvidia_present"])


class DetachedWorkerTest(SistemBase):
    def test_tara_writes_cache_preserves_shown_and_skips_deleted_vault(self):
        _fake_nvidia_smi(self.bindir)
        sys_root = _fake_sys(self.tmp / "sys-tara", battery=False)
        proc_root = _fake_proc(self.tmp / "proc-tara")
        with mock.patch.object(sistem, "SYS_ROOT", sys_root), \
                mock.patch.object(sistem, "PROC_ROOT", proc_root):
            rc = cli.main(["sistem", "--tara", "--vault", str(self.root)])
        self.assertEqual(rc, 0)
        cached = json.loads((self.root / sistem.CACHE_REL).read_text(encoding="utf-8"))
        self.assertIs(cached["not_gosterildi"], False)
        self.assertTrue(cached["nvidia_present"])
        # Gösterildi işaretlendikten sonra yarışan bir `--tara` işareti geri almamalı.
        sistem.mark_shown(self.root, NOW)
        with mock.patch.object(sistem, "SYS_ROOT", sys_root), \
                mock.patch.object(sistem, "PROC_ROOT", proc_root):
            rc2 = cli.main(["sistem", "--tara", "--vault", str(self.root)])
        self.assertEqual(rc2, 0)
        cached2 = json.loads((self.root / sistem.CACHE_REL).read_text(encoding="utf-8"))
        self.assertIs(cached2["not_gosterildi"], True)
        # Silinmiş vault'u yeniden yaratmaz.
        gone = self.tmp / "silinmis-vault"
        self.assertIsNone(sistem.write_cache(gone, cached2))
        self.assertFalse(gone.exists())


class CliAndPrefsTest(SistemBase):
    def test_cli_sistem_read_only_text_and_json(self):
        _fake_nvidia_smi(self.bindir)
        sys_root = _fake_sys(self.tmp / "sys-cli", battery=True)
        proc_root = _fake_proc(self.tmp / "proc-cli", cpu_model="CLI Test CPU")
        self._install_fake_vektor("cpu")
        self.w(draft("Aktif bir kayıt."))

        with mock.patch.object(sistem, "SYS_ROOT", sys_root), \
                mock.patch.object(sistem, "PROC_ROOT", proc_root):
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                rc = cli.main(["sistem", "--vault", str(self.root)])
            self.assertEqual(rc, 0, err.getvalue())
            txt = out.getvalue()
            self.assertIn("CLI Test CPU", txt)
            self.assertIn("NVIDIA GeForce RTX 3050 Laptop GPU", txt)
            self.assertIn("12.8", txt)
            self.assertIn("cpu", txt.lower())
            self.assertIn("S-83", txt)
            self.assertFalse((self.root / sistem.CACHE_REL).exists(), "plain `bellek sistem` salt okunur olmalı")

            out2, err2 = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out2), contextlib.redirect_stderr(err2):
                rc2 = cli.main(["sistem", "--vault", str(self.root), "--json"])
            self.assertEqual(rc2, 0, err2.getvalue())
            j = json.loads(out2.getvalue())
            self.assertEqual(j["vector"]["state"], "cpu")
            self.assertEqual(j["vault"]["active_records"], 1)
            self.assertFalse((self.root / sistem.CACHE_REL).exists())

    def test_prefs_sistem_kontrol_toggle_validation_and_mode_preservation(self):
        self.assertTrue(views.load_prefs(self.root)["sistem_kontrol"])
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.main(["prefs", "--sistem-kontrol", "off", "--vault", str(self.root), "--json"])
        self.assertEqual(rc, 0, err.getvalue())
        self.assertFalse(json.loads(out.getvalue())["sistem_kontrol"])
        self.assertFalse(views.load_prefs(self.root)["sistem_kontrol"])

        views.save_prefs(self.root, "ekonomik")
        self.assertFalse(views.load_prefs(self.root)["sistem_kontrol"], "mod değişimi sistem_kontrol=false ayarını korumalı")

        out2, err2 = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out2), contextlib.redirect_stderr(err2):
            rc2 = cli.main(["prefs", "--sistem-kontrol", "on", "--vault", str(self.root), "--json"])
        self.assertEqual(rc2, 0, err2.getvalue())
        self.assertTrue(json.loads(out2.getvalue())["sistem_kontrol"])

        (self.root / "prefs.json").write_text(json.dumps({"sistem_kontrol": "hayir"}), encoding="utf-8", newline="")
        with self.assertRaises(ValueError):
            views.load_prefs(self.root)
        self.assertTrue(sistem.prefs_enabled(self.root), "bozuk prefs kartı düşürmez, açık sayılır")

    def test_cli_sistem_works_without_vault_and_docs_present(self):
        sys_root = _fake_sys(self.tmp / "sys-novault", battery=False)
        proc_root = _fake_proc(self.tmp / "proc-novault")
        out = io.StringIO()
        with mock.patch.object(sistem, "SYS_ROOT", sys_root), \
                mock.patch.object(sistem, "PROC_ROOT", proc_root), \
                mock.patch.object(cli, "find_vault", side_effect=SystemExit("yok")), \
                contextlib.redirect_stdout(out):
            rc = cli.main(["sistem", "--json"])
        self.assertEqual(rc, 0)
        j = json.loads(out.getvalue())
        self.assertEqual(j["vault"]["active_records"], "unknown")
        self.assertEqual(j["s83_reference"]["default"], "cpu")

        repo_root = Path(__file__).resolve().parents[1]
        en = (repo_root / "docs" / "vector-search.md").read_text(encoding="utf-8")
        tr = (repo_root / "docs" / "vector-search.tr.md").read_text(encoding="utf-8")
        inst = (repo_root / "INSTALL.md").read_text(encoding="utf-8")
        self.assertIn("## Should I use the GPU?", en)
        self.assertIn("0.23→2.6 GB", en)
        self.assertIn("CPU stays the default", en)
        self.assertIn("## GPU kullanmalı mıyım?", tr)
        self.assertIn("0,23→2,6 GB", tr)
        self.assertIn("./bellek sistem", inst)


if __name__ == "__main__":
    unittest.main()


class CudaHeaderFormats(unittest.TestCase):
    def test_reads_cuda_version_from_old_and_new_nvidia_smi_headers(self):
        from bellek import sistem
        old = "| NVIDIA-SMI 570.124.04   Driver Version: 570.124.04   CUDA Version: 12.8     |"
        new = "| NVIDIA-SMI 620.73.04              KMD Version: 620.73.04     CUDA UMD Version: 13.5     |"
        self.assertEqual(sistem._CUDA_RE.search(old).group(1), "12.8")
        self.assertEqual(sistem._CUDA_RE.search(new).group(1), "13.5")
