#!/usr/bin/env python3
"""Temiz HOME üzerinde elle sürüm/kurulum doğrulaması (INSTALL.md uçtan uca akışı, S-107, S-108, S-109).

Geçici bir HOME dizininde bu depoyu yerel olarak klonlar (ağ yok), sahte `claude` + `systemctl`
ikilileri, geçici OpenChamber `settings.json` ve çevrimdışı pip ortamıyla `bin/bellek setup ...`
çalıştırır (vektör, gece LLM ve OpenChamber bayraksız varsayılan açıktır), tüm doğrulamaları, gerçekçi
bir Claude Code oturum turunu ve ikinci `setup --no-vektor` eşgüçlülüğünü adım adım PASS/FAIL
biçiminde yazdırır. Çıkışta geçici dizin silinir (`--keep` ile tutulabilir).

Kullanım:
  python3 scripts/kurulum_sinama.py [--repo YOL] [--keep]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True
REPO_DEFAULT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_DEFAULT))

from bellek import vcs  # noqa: E402
from bellek.hosts import install  # noqa: E402


def _hermetic_bin(bindir: Path, *, with_claude: bool = False, with_systemctl: bool = False) -> Path:
    bindir.mkdir(parents=True, exist_ok=True)
    tools = {
        "git": shutil.which("git"),
        "python3": sys.executable,
        "sh": shutil.which("sh"),
        "env": shutil.which("env"),
        "dirname": shutil.which("dirname"),
    }
    for name, target in tools.items():
        if target and not (bindir / name).exists():
            (bindir / name).symlink_to(target)
    if with_claude:
        c = bindir / "claude"
        c.write_text(
            f"#!{sys.executable}\nimport json, sys\n"
            'print(json.dumps({"type": "result", "is_error": False, "result": "pong"}))\n',
            encoding="utf-8",
        )
        c.chmod(0o755)
    if with_systemctl:
        ctl = bindir / "systemctl"
        ctl.write_text(
            f"#!{sys.executable}\nimport sys\n"
            'args = sys.argv[1:]\n'
            'if "show" in args and "NextElapseUSecRealtime" in " ".join(args):\n'
            '    print("Mon 2026-12-07 03:30:00 UTC")\n'
            "sys.exit(0)\n",
            encoding="utf-8",
        )
        ctl.chmod(0o755)
    return bindir


def _clean_env(home: Path, tmpdir: Path, bindir: Path) -> dict[str, str]:
    return {
        "PATH": str(bindir),
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local" / "share"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "TMPDIR": str(tmpdir),
        "BELLEK_VEKTOR": "0",
        "BELLEK_GUNCELLEME": "0",
        "BELLEK_MODEL_TARA": "0",  # kancanın başlattığı arka plan taraması, setup'ın yazdığı dosya listesine karışmasın
        "PIP_NO_INDEX": "1",
        "PIP_INDEX_URL": "http://127.0.0.1:9/simple",
        "PIP_RETRIES": "0",
        "PIP_TIMEOUT": "1",
        "PIP_FIND_LINKS": str(tmpdir / "bos-tekerlek"),
    }


def _files_outside(home: Path, *excluded_dirs: Path) -> list[str]:
    excl = {d.resolve() for d in excluded_dirs}
    found: list[str] = []
    for dirpath, dirnames, filenames in os.walk(home):
        cur = Path(dirpath).resolve()
        if cur in excl:
            dirnames[:] = []
            continue
        dirnames[:] = [d for d in dirnames if (cur / d).resolve() not in excl]
        for fn in filenames:
            found.append((Path(dirpath) / fn).relative_to(home).as_posix())
    return sorted(found)


def _tree_hashes(root: Path, subdir: str) -> dict[str, str]:
    base = root / subdir
    if not base.is_dir():
        return {}
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(base.rglob("*.md"))
    }


class Runner:
    def __init__(self) -> None:
        self.passed = 0
        self.failed = 0

    def step(self, label: str, fn) -> bool:
        t0 = time.monotonic()
        try:
            detail = fn() or ""
        except Exception as e:  # noqa: BLE001 — insan çıktısı için adım bazında FAIL basılır
            dt = time.monotonic() - t0
            self.failed += 1
            print(f"[FAIL] {label} ({dt:.2f}s) — {e}")
            return False
        dt = time.monotonic() - t0
        self.passed += 1
        suffix = f" — {detail}" if detail else ""
        print(f"[PASS] {label} ({dt:.2f}s){suffix}")
        return True


def _run(cmd, *, cwd: Path, env: dict[str, str], stdin: str | None = None,
         shell: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd,
        cwd=str(cwd),
        env=env,
        input=stdin,
        shell=shell,
        capture_output=True,
        text=True,
        timeout=60,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Temiz HOME üzerinde bellek uçtan uca kurulum sınaması")
    ap.add_argument("--repo", default=str(REPO_DEFAULT), help="klonlanacak yerel bellek deposu (varsayılan: bu depo)")
    ap.add_argument("--keep", action="store_true", help="bitince geçici dizini silme (inceleme için)")
    args = ap.parse_args(argv)

    if not shutil.which("git"):
        print("[FAIL] ön koşul — git kurulu değil", file=sys.stderr)
        return 1

    repo = Path(args.repo).expanduser().resolve()
    root_tmp = Path(tempfile.mkdtemp(prefix="bellek-kurulum-sinama-"))
    home = root_tmp / "home"
    tmp_sub = root_tmp / "tmp"
    bindir = _hermetic_bin(root_tmp / "fakebin", with_claude=True, with_systemctl=True)
    home.mkdir()
    tmp_sub.mkdir()
    env = _clean_env(home, tmp_sub, bindir)
    setup_env = {k: v for k, v in env.items() if k != "BELLEK_VEKTOR"}
    projects = home / "bellek-projects"
    src = projects / "bellek"
    vault = home / "bellek"
    orig_claude = '{"existingSetting": true}\n'
    cset = home / ".claude" / "settings.json"
    cset.parent.mkdir(parents=True)
    cset.write_text(orig_claude, encoding="utf-8")
    orig_oc = '{"locale": "tr", "agentMemoryToolEnabled": true, "agentNotifyToolEnabled": true}\n'
    oc_set = home / ".config" / "openchamber" / "settings.json"
    oc_set.parent.mkdir(parents=True)
    oc_set.write_text(orig_oc, encoding="utf-8")

    run = Runner()
    state: dict = {}

    print(f"bellek kurulum sınaması · depo={repo} · geçici HOME={home}")
    t_total = time.monotonic()
    try:
        def s_clone():
            r = _run(["git", "clone", "--quiet", str(repo), str(src)], cwd=home, env=env)
            if r.returncode != 0:
                raise RuntimeError(r.stderr.strip() or f"exit {r.returncode}")
            return str(src)

        if not run.step("1. Yerel depodan git clone (ağsız)", s_clone):
            return 1

        def s_setup():
            r = _run([str(src / "bin" / "bellek"), "setup", str(vault), "--projects", str(projects)], cwd=home, env=setup_env)
            if r.returncode != 0:
                raise RuntimeError((r.stderr or r.stdout).strip()[-400:])
            if "global köprü" in r.stdout or cset.read_text(encoding="utf-8") != orig_claude:
                raise RuntimeError("setup kullanıcı genelindeki Claude ayarlarına dokunmamalı")
            if not (vault / ".claude" / "settings.json").is_file():
                raise RuntimeError("kasa içindeki Claude kancaları eksik")
            if "gece LLM: kuruldu (cli: claude" not in r.stdout or "bellek gece kaldir" not in r.stdout:
                raise RuntimeError(f"beklenen gece LLM çıktısı yok:\n{r.stdout}")
            oc_lines = [ln for ln in r.stdout.splitlines() if "OpenChamber:" in ln]
            if (len(oc_lines) != 1 or "agentMemoryToolEnabled=False" not in oc_lines[0]
                    or "agentKnowledgeToolEnabled=False" not in oc_lines[0]
                    or "warming.mode=session" not in oc_lines[0] or "settings.json.bellek-yedek-" not in oc_lines[0]
                    or "./bellek openchamber" not in oc_lines[0]):
                raise RuntimeError(f"beklenen OpenChamber satırı yok:\n{r.stdout}")
            vlines = [ln for ln in r.stdout.splitlines() if "vektör:" in ln]
            if len(vlines) != 1 or "bellek vektor kur" not in vlines[0]:
                raise RuntimeError(f"beklenen çevrimdışı vektör yeniden deneme satırı yok:\n{r.stdout}")
            if (home / ".local" / "share" / "bellek" / "vektor" / "venv").exists():
                raise RuntimeError("başarısız vektör kurulumundan yarım venv kaldı")
            return "vault+yerel Claude kancaları+gece LLM (cli:claude)+OpenChamber+çevrimdışı vektör fail-open"

        if not run.step("2. bin/bellek setup (INSTALL.md komutu, sahte claude/systemctl + OpenChamber + çevrimdışı pip)", s_setup):
            return 1

        def s_version():
            r = _run([str(vault / "bellek"), "--version"], cwd=vault, env=env)
            want = f"bellek {install.read_version(src)}"
            got = (r.stdout.splitlines() or [""])[0].strip()
            if r.returncode != 0 or got != want:
                raise RuntimeError(f"beklenen {want!r}, gelen {got!r} (exit {r.returncode})")
            return got

        run.step("3a. ./bellek --version paket sürümüyle eşleşir", s_version)

        def s_modules():
            package = src / "bellek"
            installed = vault / vcs.MOTOR_DIR / "bellek"
            files = sorted(p.relative_to(package) for p in package.rglob("*.py"))
            if not files:
                raise RuntimeError("kaynak pakette Python dosyası yok")
            for rel in files:
                if (installed / rel).read_bytes() != (package / rel).read_bytes():
                    raise RuntimeError(f"kurulan modül kaynaktan farklı: {rel}")
            return f"{len(files)} Python dosyası"

        run.step("Gömülü motorun tüm modülleri kaynakla eşleşir", s_modules)

        def s_doctor():
            r = _run([str(vault / "bellek"), "doctor"], cwd=vault, env=env)
            first = (r.stdout.splitlines() or [""])[0]
            if r.returncode != 0 or not r.stdout.startswith("TAMAM"):
                raise RuntimeError(f"exit {r.returncode}: {r.stdout.strip()[:300]} {r.stderr.strip()[:200]}")
            return first

        run.step("3b. ./bellek doctor TAMAM döner", s_doctor)

        def s_recall():
            r = _run([str(vault / "bellek"), "recall", "deneme"], cwd=vault, env=env)
            if r.returncode != 0:
                raise RuntimeError(f"exit {r.returncode}: {r.stderr.strip()[:300]}")
            return "exit 0 (sözcüksel fail-open)"

        run.step("3c. ./bellek recall deneme hatasız çıkar", s_recall)

        def s_git():
            if not (vault / ".git").exists():
                raise RuntimeError(".git yok")
            r = _run(["git", "-C", str(vault), "rev-list", "--count", "HEAD"], cwd=home, env=env)
            if r.returncode != 0 or int(r.stdout.strip()) < 1:
                raise RuntimeError(f"commit yok: {r.stderr.strip()}")
            return f"{r.stdout.strip()} commit"

        run.step("3d. Vault git deposu ve en az 1 commit var", s_git)

        def s_hosts():
            missing = []
            for h in install.HOSTS:
                for rel in vcs.HOST_FILES[h]:
                    if not (vault / rel).is_file():
                        missing.append(f"{h}:{rel}")
            if missing:
                raise RuntimeError(f"eksik host dosyası: {missing}")
            return f"{len(install.HOSTS)} host ({', '.join(install.HOSTS)})"

        run.step("3e. install.HOSTS içindeki tüm host dosyaları vault'ta", s_hosts)

        def s_outside():
            oc_baks = sorted(oc_set.parent.glob("settings.json.bellek-yedek-*"))
            if len(oc_baks) != 1:
                raise RuntimeError(f"tam 1 OpenChamber yedeği bekleniyordu, bulunan: {oc_baks}")
            want_outside = sorted([
                ".claude/settings.json",
                ".config/bellek/openchamber.json",
                ".config/openchamber/session-warming.json",
                ".config/opencode/opencode.json",
                ".config/systemd/user/bellek-bakim.service",
                ".config/systemd/user/bellek-bakim.timer",
                ".config/bellek/config.json",
                ".config/bellek/gece.env",
                ".config/bellek/gece.json",
                ".config/openchamber/settings.json",
                f".config/openchamber/{oc_baks[0].name}",
                ".config/systemd/user/bellek-gece.service",
                ".config/systemd/user/bellek-gece.timer",
            ])
            state["want_outside"] = want_outside
            got = _files_outside(home, vault, projects)
            if got != want_outside:
                raise RuntimeError(f"beklenen {want_outside}, bulunan {got}")
            if cset.read_text(encoding="utf-8") != orig_claude:
                raise RuntimeError("genel Claude ayarları değişti")
            warming = json.loads((oc_set.parent / "session-warming.json").read_text(encoding="utf-8"))
            opencode = json.loads((home / ".config" / "opencode" / "opencode.json").read_text(encoding="utf-8"))
            if warming.get("enabled") is not True or opencode.get("compaction") != {"buffer": "60%", "keep": {"tokens": 30000}}:
                raise RuntimeError("oturum ısıtma veya sıkıştırma ayarı hatalı")
            if oc_baks[0].read_text(encoding="utf-8") != orig_oc:
                raise RuntimeError("OpenChamber yedeği özgün içerikle eşleşmiyor")
            oc_merged = json.loads(oc_set.read_text(encoding="utf-8"))
            if oc_merged != {"locale": "tr", "agentMemoryToolEnabled": False,
                             "agentNotifyToolEnabled": True, "agentKnowledgeToolEnabled": False}:
                raise RuntimeError(f"OpenChamber ayarları beklenildiği gibi güncellenmedi: {oc_merged}")
            genv = (home / ".config" / "bellek" / "gece.env").read_text(encoding="utf-8")
            if "BELLEK_LLM_CLI=claude" not in genv:
                raise RuntimeError(f"gece.env beklenen CLI ayarını taşımıyor: {genv!r}")
            return f"{len(got)} dosya (config, Claude ayarları korundu, OpenChamber+yedek, gece 0600 + systemd timer)"

        run.step("3f. Vault ve projeler dışında yalnız beklenen ayar/yedek/gece/OpenChamber dosyaları", s_outside)

        def s_gece_durum():
            r = _run([str(vault / "bellek"), "gece", "durum", "--json"], cwd=vault, env=env)
            if r.returncode != 0:
                raise RuntimeError(f"exit {r.returncode}: {r.stderr.strip()[:300]}")
            d = json.loads(r.stdout)
            if (d.get("enabled"), d.get("backend"), d.get("cli"), d.get("scheduler")) != (True, "cli", "claude", "systemd"):
                raise RuntimeError(f"beklenmeyen gece durum: {d}")
            return "AÇIK, backend=cli, cli=claude, scheduler=systemd"

        run.step("3g. ./bellek gece durum CLI arka ucunu raporlar", s_gece_durum)

        def s_claude_turn():
            settings = json.loads((vault / ".claude" / "settings.json").read_text(encoding="utf-8"))
            hook_env = {**env, "CLAUDE_PROJECT_DIR": str(vault)}

            def call(event: str, payload: dict) -> dict:
                hook_cmd = settings["hooks"][event][0]["hooks"][0]["command"]
                r = _run(f"{hook_cmd} --event {event}", cwd=vault, env=hook_env,
                         stdin=json.dumps(payload), shell=True)
                if r.returncode != 0:
                    raise RuntimeError(f"{event} exit {r.returncode}: {r.stderr.strip()[:300]}")
                return json.loads(r.stdout)

            sid = "claude-manual-e2e-1"
            st1 = call("SessionStart", {"hook_event_name": "SessionStart", "session_id": sid,
                                        "source": "startup", "cwd": str(vault)})
            ctx1 = st1.get("hookSpecificOutput", {}).get("additionalContext", "")
            if "bellek memory card:" not in ctx1:
                raise RuntimeError("SessionStart çıktısında kart yok")
            m = re.search(r"Session id: ([0-9a-f]+)\.", ctx1)
            if not m:
                raise RuntimeError("SessionStart kartında Session id yok")
            skey = m.group(1)

            call("UserPromptSubmit", {"hook_event_name": "UserPromptSubmit", "session_id": sid,
                                      "cwd": str(vault),
                                      "prompt": "From now on, always keep your replies short and direct."})

            before = int(_run(["git", "-C", str(vault), "rev-list", "--count", "HEAD"], cwd=home, env=env).stdout.strip())
            pref = "Always keep replies short and direct."
            wr = _run([
                str(vault / "bellek"), "write", "--kind", "preference", "--text", pref,
                "--source-type", "user", "--ref", f"session:{skey}",
                "--quote", "always keep your replies short and direct",
                "--authored-by", "user", "--session", skey,
            ], cwd=vault, env=env)
            if wr.returncode != 0 or "written:" not in wr.stdout:
                raise RuntimeError(f"write başarısız: {wr.stdout.strip()} {wr.stderr.strip()}")
            after = int(_run(["git", "-C", str(vault), "rev-list", "--count", "HEAD"], cwd=home, env=env).stdout.strip())
            if after <= before:
                raise RuntimeError(f"write yeni commit oluşturmadı ({before} -> {after})")

            stop = call("Stop", {"hook_event_name": "Stop", "session_id": sid, "cwd": str(vault),
                                 "stop_hook_active": False})
            if stop.get("decision") == "block":
                raise RuntimeError(f"Stop beklenmedik biçimde engelledi: {stop}")

            sid2 = "claude-manual-e2e-2"
            st2 = call("SessionStart", {"hook_event_name": "SessionStart", "session_id": sid2,
                                        "source": "startup", "cwd": str(vault)})
            ctx2 = st2.get("hookSpecificOutput", {}).get("additionalContext", "")
            if pref not in ctx2:
                raise RuntimeError("ikinci SessionStart kartı yazılan tercihi içermiyor")
            if not re.search(r"^- \[@[a-z2-7]{4,}\] " + re.escape(pref), ctx2, re.M):
                raise RuntimeError("ikinci SessionStart kartında varsayılan kısa kimlik yok")
            call("Stop", {"hook_event_name": "Stop", "session_id": sid2, "cwd": str(vault),
                          "stop_hook_active": False})
            state["notes"] = _tree_hashes(vault, "notes")
            state["pinned"] = _tree_hashes(vault, "pinned")
            state["head"] = _run(["git", "-C", str(vault), "rev-parse", "HEAD"], cwd=home, env=env).stdout.strip()
            return f"session={skey}, commit {before}->{after}, 2. kartta tercih + kısa kimlik doğrulandı"

        run.step("4. Claude Code turu (SessionStart -> UserPromptSubmit -> write -> Stop -> 2. SessionStart)", s_claude_turn)

        def s_idempotent():
            r = _run([str(src / "bin" / "bellek"), "setup", str(vault), "--projects", str(projects),
                      "--no-vektor"], cwd=home, env=setup_env)
            if r.returncode != 0:
                raise RuntimeError((r.stderr or r.stdout).strip()[-400:])
            if "zaten kurulu" not in r.stdout:
                raise RuntimeError(f"ikinci setup gece için zaten kurulu demedi:\n{r.stdout}")
            if "ayarlar zaten önerilen değerlerde" not in r.stdout:
                raise RuntimeError(f"ikinci setup OpenChamber için zaten uyumlu demedi:\n{r.stdout}")
            if "vektör:" in r.stdout:
                raise RuntimeError(f"--no-vektor vektörü atlamadı:\n{r.stdout}")
            if state.get("notes") != _tree_hashes(vault, "notes"):
                raise RuntimeError("ikinci setup notes/ içeriğini değiştirdi")
            if state.get("pinned") != _tree_hashes(vault, "pinned"):
                raise RuntimeError("ikinci setup pinned/ içeriğini değiştirdi")
            head2 = _run(["git", "-C", str(vault), "rev-parse", "HEAD"], cwd=home, env=env).stdout.strip()
            if state.get("head") != head2:
                raise RuntimeError(f"ikinci setup HEAD değiştirdi ({state.get('head')} -> {head2})")
            got = _files_outside(home, vault, projects)
            if got != state.get("want_outside"):
                raise RuntimeError(f"ikinci setup dış dosyaları değiştirdi: {got}")
            if cset.read_text(encoding="utf-8") != orig_claude:
                raise RuntimeError("ikinci setup genel Claude ayarlarını değiştirdi")
            doc = _run([str(vault / "bellek"), "doctor"], cwd=vault, env=env)
            if doc.returncode != 0 or not doc.stdout.startswith("TAMAM"):
                raise RuntimeError(f"doctor2 başarısız: {doc.stdout.strip()[:300]}")
            return "veri, HEAD ve dış dosyalar değişmedi, doctor TAMAM"

        run.step("5. İkinci setup --no-vektor eşgüçlülüğü (idempotency)", s_idempotent)
    finally:
        if args.keep:
            print(f"not: geçici dizin korundu: {root_tmp}")
        else:
            shutil.rmtree(root_tmp, ignore_errors=True)

    total = run.passed + run.failed
    dt_all = time.monotonic() - t_total
    verdict = "PASS" if run.failed == 0 else "FAIL"
    print(f"\nSONUÇ: {verdict} ({run.passed}/{total}, {dt_all:.2f}s)")
    return 0 if run.failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
