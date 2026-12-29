import shutil
import shutil
import os
import sys
import tempfile
import unittest
from pathlib import Path

from bellek import vault

NOW = "2026-11-12T12:00:00Z"
# Öneri onayı (`cmd_proposals`) kapıyı `cli.utcnow()` ile denetler. Testler öneriyi sabit tarihte (gece koşusu
# 2026-11-12T14:00Z) üretir; gerçek saat kullanılırsa öneri 30 günlük süresi dolunca (2026-12-12T14:00Z) "expired"
# ile reddedilir ve test takvime bağlı kırmızıya döner. Onay anı bu sabite sabitlenir.
ONAY_ANI = "2026-11-12T16:00:00Z"


def src(ref="test:ref"):
    return {"type": "tool", "ref": ref}


# Temiz alt süreç ortamı: tests/__init__'in BELLEK_VEKTOR=0'ı os.environ'dan gelmez; burada açıkça kapatılır, yoksa
# geliştiricinin gerçek vektor.json'ı okunur ve her geçici vault için vektör sunucusu açılır.
# TMPDIR: alt sürecin geçici dosyaları koşu kökünde açılsın (tests/__init__ çıkışta siler); BELLEK_GUNCELLEME=0:
# ayrık güncelleme denetimi başlatılmasın.
CLEAN_ENV = {"PATH": "/usr/bin:/bin", "BELLEK_VEKTOR": "0", "BELLEK_GUNCELLEME": "0", "BELLEK_MODEL_TARA": "0",
             "BELLEK_GECE_ZAMANLAYICI": "0", "BELLEK_KOPRU_TEMIZLE": "0", "BELLEK_UZAK_ONAY": "0", "BELLEK_DERLEME": "0",
             "TMPDIR": tempfile.gettempdir()}


def _windows_clean_env(env: dict) -> dict:
    """Windows'ta "/usr/bin:/bin" anlamsızdır ve SystemRoot olmadan alt süreç (cmd, py, git) açılamaz. Kullanıcı
    CLI'leri (claude, opencode) yine dışarıda kalsın diye PATH yalnız sistem dizinleri + bu Python + git'tir."""
    import os
    import sys

    root = os.environ.get("SystemRoot", r"C:\Windows")
    dirs = [os.path.join(root, "System32"), root, os.path.dirname(sys.executable)]
    git = shutil.which("git")
    if git:
        dirs.append(os.path.dirname(git))
    keep = ("SystemRoot", "SystemDrive", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERPROFILE", "APPDATA",
            "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES", "HOMEDRIVE", "HOMEPATH")
    out = {k: os.environ[k] for k in keep if k in os.environ}
    out.update(env)
    out["PATH"] = os.pathsep.join(dict.fromkeys(dirs))
    out["TEMP"] = out["TMP"] = env["TMPDIR"]
    return out


if __import__("os").name == "nt":
    CLEAN_ENV = _windows_clean_env(CLEAN_ENV)


def _sh_to_py(sh_body: str) -> str:
    """Basit POSIX sh gövdesini (exit / echo / true / false) Windows'ta çalışacak Python betiğine çevirir."""
    lines = ["import sys"]
    for raw in sh_body.splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        if s == "true":
            continue
        if s == "false":
            lines.append("sys.exit(1)")
            continue
        if s == "exit":
            lines.append("sys.exit(0)")
            continue
        if s.startswith("exit "):
            code = s[5:].strip()
            if code.lstrip("-").isdigit():
                lines.append(f"sys.exit({int(code)})")
                continue
        if s == "echo" or s.startswith("echo "):
            rest = s[4:].strip()
            stream = "stdout"
            if rest.endswith("1>&2"):
                stream = "stderr"
                rest = rest[:-4].strip()
            elif rest.endswith(">&2"):
                stream = "stderr"
                rest = rest[:-3].strip()
            if len(rest) >= 2 and rest[0] == rest[-1] and rest[0] in ("'", '"'):
                rest = rest[1:-1]
            lines.append(f"sys.{stream}.write({(rest + chr(10))!r})")
            continue
        raise ValueError(f"fake_cli: karmaşık sh_body için py_body verin: {raw!r}")
    return "\n".join(lines) + "\n"


def sh(p) -> str:
    """Komut metnine gömülen yol: Git Bash'te kullanıcının yazacağı biçim (`C:/Users/<ad>/...`). Tırnaksız `C:\\x` bash'te
    `C:x` olur (ters eğik çizgi kaçıştır); kapı bunu doğru modeller. Linux'ta metin değişmez."""
    return Path(p).as_posix()


def claude_hook_shell(cmd: str) -> tuple:
    """Claude Code'un kanca kabuğu (code.claude.com/docs/en/hooks, "Exec form and shell form"): POSIX'te `sh -c`,
    Windows'ta Git Bash (yoksa PowerShell). `(args, shell)` döner; Windows'ta Git Bash yoksa test atlanır.
    `bash` PATH'ten aranmaz: Windows'ta o WSL'in `System32\\bash.exe`'si olabilir."""
    if os.name != "nt":
        return cmd, True
    git = shutil.which("git")
    bash = Path(git).resolve().parent.parent / "bin" / "bash.exe" if git else None
    if bash is None or not bash.is_file():
        raise unittest.SkipTest("Git Bash yok (Claude Code Windows'ta kanca komutunu Git Bash ile çalıştırır)")
    return [str(bash), "-c", cmd], False


_WIN_LAUNCHER: list = []


def _win_fake_node(bindir: Path) -> None:
    """Windows: `bindir/node.exe` = venv Python başlatıcısı (koşu başına bir kez kurulur, kopyalanır)."""
    import subprocess
    if not _WIN_LAUNCHER:
        v = Path(tempfile.mkdtemp(prefix="bellek-fake-node-")) / "v"
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(v)], check=True, capture_output=True)
        _WIN_LAUNCHER.append(v)
    v = _WIN_LAUNCHER[0]
    if not (bindir / "node.exe").exists():
        shutil.copy2(v / "Scripts" / "python.exe", bindir / "node.exe")
    cfg = bindir.parent / "pyvenv.cfg"
    if not cfg.exists():
        shutil.copy2(v / "pyvenv.cfg", cfg)


def sahte_bwrap(bindir: Path) -> Path:
    """Yalıtmadan çalıştıran bwrap: sahte agy testleri bwrap'sız sistemde de koşar (gerçeği: test_agy_kafes)."""
    return fake_cli(bindir, "bwrap", "", "import os, subprocess, sys\na = sys.argv[sys.argv.index('--') + 1:]\n"
                    "if os.name == 'nt': sys.exit(subprocess.call(a))\nos.execv(a[0], a)\n")


def fake_cli(bindir: Path, name: str, sh_body: str = "", py_body: str | None = None) -> Path:
    """PATH üzerine konup adıyla bulunan sahte CLI oluşturur.

    POSIX'te (Linux/macOS): `sh_body` varsa `#!/bin/sh`, yoksa `#!<sys.executable>` betiği (`0755`).
    Windows'ta: npm biçimi — `name.cmd` cmd-shim'i, `node_modules/name/cli.js` (Python betiği) ve `node.exe` (venv başlatıcısı).
    """
    if not sh_body and py_body is None:
        raise ValueError("fake_cli: sh_body veya py_body gerekli")
    bindir = Path(bindir)
    bindir.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        body = py_body if py_body is not None else _sh_to_py(sh_body)
        # Gerçek npm kurulumunun biçimi: `name.cmd` cmd-shim'i + `node_modules/name/cli.js` + yanında `node.exe`.
        # Ürün (`_proc.safe_argv`) sarmalayıcıyı `node.exe cli.js` çağrısına çözer; cmd.exe'ye uğramaz. Burada
        # `node.exe`, venv'in Python başlatıcısıdır (yeniden adlandırılınca da çalışır; `pyvenv.cfg` bir üst dizinde
        # beklenir) ve `cli.js` aslında Python betiğidir: test, üründe gerçek npm CLI'nin izleyeceği yolu sınar.
        js = bindir / "node_modules" / name / "cli.js"
        js.parent.mkdir(parents=True, exist_ok=True)
        # Gerçek CLI kendi adını bilir; sahte betik adını `argv[0]` tabanından okur (`cli.js` değil, `name`).
        head = f"import sys\nsys.stdout.reconfigure(encoding='utf-8')\nsys.argv[0] = {str(bindir / name)!r}\n"
        js.write_text(head + body, encoding="utf-8", newline="\n")
        _win_fake_node(bindir)
        cmd = bindir / f"{name}.cmd"
        cmd.write_bytes((f'@ECHO off\r\nSETLOCAL\r\nSET dp0=%~dp0\r\n"%dp0%\\node.exe"  '
                         f'"%dp0%\\node_modules\\{name}\\cli.js" %*\r\n').encode("utf-8"))
        return cmd
    p = bindir / name
    if sh_body:
        content = sh_body if sh_body.startswith("#!") else "#!/bin/sh\n" + sh_body
    else:
        assert py_body is not None
        content = py_body if py_body.startswith("#!") else f"#!{sys.executable}\n" + py_body
    p.write_text(content, encoding="utf-8", newline="\n")
    p.chmod(0o755)
    return p


def draft(text, kind="fact", **kw):
    # G-01: kartın "apply these" bölümleri yalnız kullanıcı kaynaklı tercih/dersi taşır. Tercih/ders taslağı
    # varsayılan olarak kullanıcının doğrulanmış beyanıdır; ajan kaynaklı olanı sınayan test `authored_by="agent"`
    # (ya da başka yazar) verir.
    if kind in ("preference", "lesson") and "authored_by" not in kw:
        kw["authored_by"] = "user"
        kw["extra"] = {"_user_verified": True, **(kw.get("extra") or {})}
    return vault.Draft(kind=kind, text=text, source=kw.pop("source", src()), **kw)


def merge_meta(root, older, newer, pid="elle-birlestir"):
    """Elle (ya da eski sürümde) yazılmış insan onaylı `merge` önerisi; S-177'den beri gece turu bunu üretmez."""
    from bellek import index
    conn = index.connect(root)
    try:
        h = {r["id"]: r["content_hash"] for r in conn.execute("SELECT id, content_hash FROM notes_meta")}
    finally:
        conn.close()
    return {"id": pid, "action": "merge", "targets": [older], "keep": newer, "created": "2026-11-12T13:30:00Z",
            "expires_at": "2026-12-12T13:30:00Z", "rationale": "elle birleştirme önerisi",
            "evidence": [{"id": older, "content_hash": h[older]}, {"id": newer, "content_hash": h[newer]}]}


def merge_proposal(root, older, newer, pid="elle-birlestir"):
    """`merge_meta` önerisini `proposals/` altına yazar ve kimliğini döndürür."""
    from bellek import index, night
    conn = index.connect(root)
    try:
        t = {r["id"]: r["text"] for r in conn.execute("SELECT id, text FROM notes_meta")}
    finally:
        conn.close()
    body = (f"# Benzer kayıt incelemesi\n\nAynı olguysa eskisini arşivle (approve); farklı olguysa reddet.\n\n"
            f"- eski: [{older}] {t[older]}\n- yeni: [{newer}] {t[newer]}\n")
    assert night._write_proposal(root, merge_meta(root, older, newer, pid), body)
    return pid


class VaultCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="bellek-test-"))
        self.root = vault.init_vault(self.tmp / "v")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def w(self, *drafts, now=NOW):
        return vault.write(self.root, list(drafts), now=now, turn_id="t")

    def notes(self):
        return sorted(p for p in (self.root / "notes").rglob("*.md"))


def assert_mode(tc: unittest.TestCase, path, mode: int) -> None:
    """POSIX izin bitlerini doğrular. Windows'ta izin bitleri yoktur (stat hep 0o666/0o444 döner) ve NTFS ACL
    sıkılaştırması kapsam dışıdır (docs/DECISIONS.md, çapraz platform): orada denetim atlanır."""
    import os
    import stat
    if os.name == "nt":
        return
    tc.assertEqual(oct(stat.S_IMODE(Path(path).stat().st_mode)), oct(mode), str(path))



KANAL_YOK = object()  # onay penceresi, terminal ve Telegram yok


def onay_taklidi(onay) -> dict:
    """`yetki.ask_consent` için mock anahtarları: True/False kararı ya da KANAL_YOK."""
    from bellek import yetki
    return {"side_effect": yetki.YetkiError("onay alınamadı")} if onay is KANAL_YOK else {"return_value": onay}


def tamper_warned(out) -> bool:
    """Tur sonu kurcalama/gizli bilgi uyarısı verildi mi? Uyarı engellemez: claude/codex'te `systemMessage` notudur."""
    return isinstance(out, dict) and out.get("decision") != "block" and "bellek: " in (out.get("systemMessage") or "")
