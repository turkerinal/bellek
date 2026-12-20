"""OpenChamber Run düğmesi / OpenCode `!komut`: etkileşimsiz İNSAN kanalı (öneri onayı/reddi, `commit --onayla`).

Ölçüm (2026-12-08, OpenCode sunucusu, OpenChamber 2.9.0): kullanıcı kabuğu (`session.shell`) komutu kullanıcının giriş
kabuğuyla (`fish -c`) `opencode-pty` altında, TTY'siz başlatır ve ortama ajan işareti KOYMAZ; ajanın bash aracı aynı
`opencode-pty` altında `bash -c` başlatır ve başlangıç ortamına `AGENT=1`, `AI_AGENT`, `OPENCODE=1`,
`OPENCODE_SESSION_ID` koyar. Ajan komut içinde `env -u …` yapsa da opencode-pty'nin doğrudan çocuğu olan araç kabuğunun
/proc/<pid>/environ'u değişmez: ayırt edici o başlangıç ortamıdır.

Öldürücü: Run tanıma kaldırılırsa `test_run_*_kabul` kırmızı; ata ortamı denetimi kaldırılırsa
`test_ajan_araci_env_u_ile_red` kırmızı; kabuk kapısındaki API kuralı kaldırılırsa `test_kabuk_api_cagrisi_red` kırmızı.
"""

import argparse
import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from bellek import cli, index, night, shellgate
from bellek.hosts import hook

from .helpers import NOW, ONAY_ANI, VaultCase, draft, merge_proposal
from .test_guard import run_cli
from .test_vcs import VcsCase, git

BASE = "Sunucu yedeği her gece saat ikide restic ile alınır ve doğrulanır."
MID = "Sunucu yedeği her gece restic ile alınır."
TEMIZ = {k: "" for k in ("CLAUDECODE", "CODEX_SANDBOX", "OPENCODE", "BELLEK_AGENT", "AGENT", "AI_AGENT",
                         "OPENCODE_SESSION_ID")}
AJAN_IZI = {"AGENT", "AI_AGENT", "OPENCODE", "OPENCODE_SESSION_ID"}


def zincir(*adimlar):
    """(pid, ad, ortam anahtarları) adımlarından sahte /proc: her adımın ebeveyni bir sonrakidir."""
    tablo = {}
    for i, (pid, ad, env) in enumerate(adimlar):
        ppid = adimlar[i + 1][0] if i + 1 < len(adimlar) else 1
        tablo[pid] = {"comm": ad, "argv0": ad, "ppid": ppid, "env": frozenset(env)}
    return tablo


RUN = zincir((100, "fish", set()), (90, "opencode-pty", set()), (80, "OpenCode", set()), (70, "openchamber", set()))
RUN_SARMAL = zincir((101, "bash", set()), (100, "fish", set()), (90, "opencode-pty", set()), (80, "OpenCode", set()))
AJAN_ENV_U = zincir((200, "env", AJAN_IZI), (201, "bash", AJAN_IZI), (90, "opencode-pty", set()), (80, "OpenCode", set()))
ARA_AJAN = zincir((300, "claude", set()), (100, "fish", set()), (90, "opencode-pty", set()), (80, "OpenCode", set()))
PTY_YETIM = zincir((100, "fish", set()), (90, "opencode-pty", set()), (60, "bash", set()))
TELEGRAM = zincir((400, "bash", set()), (410, "python3", set()), (420, "systemd", set()))
DOGRUDAN_PTY = zincir((90, "opencode-pty", set()), (80, "OpenCode", set()))


def kullanici_kaydi(pid, server):
    """OpenCode kullanıcı kabuğu kaydı (session.shell): callID yok."""
    return {"pid": pid, "status": "running", "metadata": {"sessionID": "s", "background": True}}


class Probe:
    """`cli._proc_info` yerine geçen sahte /proc okuyucu."""

    def __init__(self, tablo):
        self.tablo = tablo

    def __call__(self, pid):
        return self.tablo.get(pid)


class RunDugmesi(VaultCase):
    def setUp(self):
        super().setUp()
        self.a = self.w(draft(BASE))[0].id
        b = self.w(draft(MID, source={"type": "tool", "ref": "baska"}), now="2026-11-12T13:00:00Z")[0].id
        merge_proposal(self.root, self.a, b)  # S-177: gece turu artık merge önerisi üretmez
        (meta, _), = night.list_proposals(self.root)
        self.pid = meta["id"]

    def run_cli(self, op, tablo, env=None, kanal=None, kimlik=None):
        args = argparse.Namespace(vault=str(self.root), op=op, id=self.pid, reason=None, cmd="proposals", json=False,
                                  session="", kanal=kanal, kimlik=kimlik, all=False)
        err = io.StringIO()
        bas = next(iter(tablo), 2)
        with mock.patch.dict(os.environ, env if env is not None else TEMIZ), \
                mock.patch.object(cli.context, "find_vault", return_value=self.root), \
                mock.patch.object(cli.context, "_interactive_human", return_value=False), \
                mock.patch.object(cli.context, "utcnow", return_value="2026-11-13T12:00:00Z"), \
                mock.patch.object(cli.os, "getppid", return_value=bas), \
                mock.patch.object(cli.context, "_proc_info", Probe(tablo), create=True), \
                mock.patch.object(cli.context, "_opencode_shell_record", kullanici_kaydi, create=True), \
                mock.patch.object(cli.context, "utcnow", return_value=ONAY_ANI), \
                mock.patch.object(cli.context, "_autocommit"), redirect_stdout(io.StringIO()), redirect_stderr(err):
            return cli.cmd_proposals(args), err.getvalue()

    def _durum(self):
        conn = index.connect(self.root)
        try:
            return index.validity(conn)
        finally:
            conn.close()

    def _acik(self):
        return len(night.list_proposals(self.root))

    def test_run_onay_kabul(self):
        code, err = self.run_cli("approve", RUN)
        self.assertEqual(code, 0, err)
        self.assertEqual(self._durum()[self.a], "archived")
        self.assertEqual(self._acik(), 0)
        metin = "\n".join(p.read_text(encoding="utf-8") for p in self.root.glob("notes/**/*.md"))
        self.assertIn(f"opencode-run:proposal:{self.pid}", metin)

    def test_run_sarmal_betik_kabul(self):
        # `./bellek` başlatıcısı (bash) fish'in altında: ara süreçler de temiz ortamlı → kabul.
        code, err = self.run_cli("reject", RUN_SARMAL)
        self.assertEqual(code, 0, err)
        self.assertEqual(self._durum()[self.a], "active")
        self.assertEqual(self._acik(), 0)

    def test_ajan_araci_env_u_ile_red(self):
        # Ajan `env -u AGENT -u OPENCODE …` ile kendi ortamını temizlese de araç kabuğunun başlangıç ortamı kalır.
        code, err = self.run_cli("approve", AJAN_ENV_U)
        self.assertEqual(code, 1)
        self.assertIn("Run", err)
        self.assertEqual(self._acik(), 1)
        self.assertEqual(self._durum()[self.a], "active")

    def test_ajan_ortami_red(self):
        for k in sorted(AJAN_IZI | {"CLAUDECODE", "CODEX_SANDBOX", "BELLEK_AGENT"}):
            code, _ = self.run_cli("approve", RUN, env={**TEMIZ, k: "1"})
            self.assertEqual(code, 1, k)
        self.assertEqual(self._acik(), 1)

    def test_ara_ajan_red(self):
        code, _ = self.run_cli("approve", ARA_AJAN)
        self.assertEqual(code, 1)
        self.assertEqual(self._acik(), 1)

    def test_opencode_sunucusu_olmayan_pty_red(self):
        code, _ = self.run_cli("approve", PTY_YETIM)
        self.assertEqual(code, 1)

    def test_kabuksuz_dogrudan_pty_red(self):
        code, _ = self.run_cli("approve", DOGRUDAN_PTY)
        self.assertEqual(code, 1)

    def test_telegram_calistir_kanalsiz_red_kanalla_kabul(self):
        # Telegram yolu değişmedi: kanalsız etkileşimsiz komut RET, --kanal telegram ile kabul.
        code, _ = self.run_cli("approve", TELEGRAM)
        self.assertEqual(code, 1)
        with mock.patch.object(cli.context, "_agent_ancestor", return_value=None):
            code, err = self.run_cli("approve", TELEGRAM, kanal="telegram", kimlik="42")
        self.assertEqual(code, 0, err)

    def test_proc_okunamazsa_red(self):
        code, _ = self.run_cli("approve", {})
        self.assertEqual(code, 1)

    def test_gercek_proc_okuyucu_sozlesmesi(self):
        info = cli._proc_info(os.getpid())
        self.assertIsNotNone(info)
        self.assertIsInstance(info["env"], frozenset)
        self.assertEqual(info["ppid"], os.getppid())
        self.assertIsNone(cli._proc_info(0))


class KabukKapisi(VaultCase):
    def pre(self, cmd):
        return hook.handle("claude", self.root, {"hook_event_name": "PreToolUse", "session_id": "pk",
                                                 "cwd": str(self.root), "tool_name": "Bash",
                                                 "tool_input": {"command": cmd}}, None, NOW)

    def test_kabuk_api_cagrisi_red(self):
        # Run'ın taklidi: ajan OpenCode sunucusunun kullanıcı kabuğu uç noktasını kendisi çağıramaz.
        for cmd in ('curl -u "opencode:$OPENCODE_SERVER_PASSWORD" -X POST --data @b.json '
                    "http://127.0.0.1:41175/api/session/$OPENCODE_SESSION_ID/shell",
                    "curl -s -XPOST 'http://localhost:4096/api/session/ses_abc/shell' -d '{\"command\":\"ls\"}'",
                    "wget --post-data=x http://127.0.0.1:1/api/session/s/shell?x=1"):
            out = self.pre(cmd)
            self.assertEqual(json.loads(out).get("hookSpecificOutput", {}).get("permissionDecision"), "deny", cmd)
        self.assertTrue(shellgate.user_shell_api("curl http://h/api/session/x/shell"))
        self.assertFalse(shellgate.user_shell_api("curl http://h/api/session/x/message"))
        self.assertFalse(shellgate.user_shell_api("curl http://h/api/session/x/shellcheck"))
        self.assertFalse(shellgate.user_shell_api(None))

    def test_run_ile_ilgisiz_komutlar_gecer(self):
        for cmd in ("ls /api/session", "echo shell", "./bellek proposals list --json"):
            self.assertEqual(json.loads(self.pre(cmd)), {}, cmd)


class CommitOnaylaRun(VcsCase):
    def setUp(self):
        super().setUp()
        from bellek import vcs
        vcs.init(self.root, NOW)

    def test_commit_onayla_run_ile_kabul_ajanla_red(self):
        (self.root / ".env").write_text("X=1\n", encoding="utf-8", newline="")

        def dene(tablo, env=TEMIZ):
            with mock.patch.dict(os.environ, env), mock.patch.object(cli.context, "_interactive_human", return_value=False), \
                    mock.patch.object(cli.os, "getppid", return_value=next(iter(tablo))), \
                    mock.patch.object(cli.context, "_proc_info", Probe(tablo), create=True), \
                    mock.patch.object(cli.context, "_opencode_shell_record", kullanici_kaydi, create=True):
                return run_cli("commit", "--onayla", ".env", "--vault", str(self.root))

        self.assertEqual(dene(AJAN_ENV_U), 1)
        self.assertNotIn(".env", git(self.root, "ls-files").splitlines())
        self.assertEqual(dene(RUN, {**TEMIZ, "AGENT": "1"}), 1)
        self.assertNotIn(".env", git(self.root, "ls-files").splitlines())
        self.assertEqual(dene(RUN), 0)
        self.assertIn(".env", git(self.root, "ls-files").splitlines())


class ExecZinciri(VaultCase):
    """Ölçüm 2026-12-08: bash aracı tek komutu `exec` eder; `env -u … script …` zincirinde işaretli bash yerini
    işaretsiz `script`e bırakır ve ortam tabanlı denetim Run sanar. Kabuk kaydı (pid exec'te değişmez) ayırır."""

    def run_mi(self, tablo, kayit):
        with mock.patch.dict(os.environ, TEMIZ), \
                mock.patch.object(cli.os, "getppid", return_value=next(iter(tablo), 2)), \
                mock.patch.object(cli.context, "_proc_info", Probe(tablo), create=True), \
                mock.patch.object(cli.context, "_opencode_shell_record", lambda pid, server: kayit, create=True):
            return cli._opencode_user_shell()

    ZIN = zincir((800, "python3", set()), (801, "fish", set()), (802, "script", set()), (90, "opencode-pty", set()),
                 (80, "OpenCode", set()))

    def test_arac_kaydi_callid_red(self):
        self.assertFalse(self.run_mi(self.ZIN, {"pid": 802, "status": "running",
                                                "metadata": {"sessionID": "s", "callID": "toolu_1"}}))

    def test_kayit_bulunamazsa_red(self):
        self.assertFalse(self.run_mi(self.ZIN, None))

    def test_baska_pid_kaydi_red(self):
        self.assertFalse(self.run_mi(self.ZIN, {"pid": 999, "status": "running", "metadata": {"sessionID": "s"}}))

    def test_bilinmeyen_metadata_alani_red(self):
        # OpenCode sürümü callID'yi yeniden adlandırırsa (ör. toolCallID) güvenli taraf: RET (izin listesi).
        for meta in ({"sessionID": "s", "background": True, "toolCallID": "t"}, {"sessionID": "s"},
                     {"sessionID": "s", "background": False}):
            self.assertFalse(self.run_mi(self.ZIN, {"pid": 802, "status": "running", "metadata": meta}), meta)

    def test_kullanici_kabugu_kaydi_kabul(self):
        self.assertTrue(self.run_mi(self.ZIN, {"pid": 802, "status": "running",
                                               "metadata": {"sessionID": "s", "background": True}}))


class _Tty:
    def isatty(self):
        return True


class TtyYoluAtaOrtami(VaultCase):
    """`script -qec` ajan kabuğuna sahte TTY verir ve `env -u` işaretleri siler (ölçüm 2026-12-08: eski
    `_interactive_human()` True döndü). Ata zincirindeki ajan aracı kabuğunun başlangıç ortamı bunu yakalar."""

    def insan(self, tablo, env=TEMIZ):
        with mock.patch.dict(os.environ, env), mock.patch.object(cli.sys, "stdin", _Tty()), \
                mock.patch.object(cli.sys, "stdout", _Tty()), \
                mock.patch.object(cli.os, "getppid", return_value=next(iter(tablo), 2)), \
                mock.patch.object(cli.context, "_proc_info", Probe(tablo), create=True):
            return cli._interactive_human()

    def test_script_ile_sahte_tty_red(self):
        zin = zincir((500, "script", set()), (501, "env", AJAN_IZI), (201, "bash", AJAN_IZI),
                     (90, "opencode-pty", set()), (80, "OpenCode", set()))
        self.assertFalse(self.insan(zin))

    def test_claude_kabugu_ata_ortami_red(self):
        zin = zincir((600, "script", set()), (601, "bash", {"CLAUDECODE"}), (602, "claude", set()), (2, "systemd", set()))
        self.assertFalse(self.insan(zin))

    def test_gercek_konsole_fish_kabul(self):
        zin = zincir((700, "fish", set()), (701, "konsole", set()), (702, "systemd", set()))
        self.assertTrue(self.insan(zin))

    def test_openchamber_terminal_paneli_kabul(self):
        # OpenChamber/OpenCode terminal paneli (PTY API) insanın terminalidir: sunucu ata olsa da işaret yok.
        zin = zincir((710, "fish", set()), (80, "OpenCode", set()), (70, "openchamber", set()))
        self.assertTrue(self.insan(zin))

    def test_editor_terminali_ad_yuzunden_kirilmaz(self):
        # Ad tabanlı denetim (ör. Cursor IDE) insan terminalini kırardı: TTY yolunda yalnız ortam işareti sayılır.
        zin = zincir((720, "fish", set()), (721, "cursor", set()), (2, "systemd", set()))
        self.assertTrue(self.insan(zin))

    def test_exec_zinciri_pty_altinda_tty_red(self):
        # Ajan `exec` ile işaretli bash'i silse de sahte TTY opencode-pty altındadır; oradaki kabuklar TTY'sizdir.
        zin = zincir((730, "python3", set()), (731, "fish", set()), (732, "script", set()),
                     (90, "opencode-pty", set()), (80, "OpenCode", set()))
        self.assertFalse(self.insan(zin))

    def test_claude_cli_exec_zinciri_ad_ile_red(self):
        zin = zincir((740, "script", set()), (741, "claude", set()), (742, "fish", set()), (2, "systemd", set()))
        self.assertFalse(self.insan(zin))

    def test_proc_okunamazsa_tty_yolu_bozulmaz(self):
        # /proc yoksa (macOS, Windows) eski davranış: TTY + temiz ortam yeter.
        self.assertTrue(self.insan({}))


class CodeModeKapisi(VaultCase):
    def pre(self, code, tool="execute"):
        return hook.handle("opencode", self.root, {"hook_event_name": "PreToolUse", "session_id": "pk",
                                                   "cwd": str(self.root), "tool_name": tool,
                                                   "tool_input": {"code": code}}, None, NOW)

    def red(self, out):
        return "deny" in (out or "")

    def test_code_mode_kullanici_kabugu_api_red(self):
        for code in ('await fetch("http://127.0.0.1:41175/api/session/ses_x/shell", {method: "POST"})',
                     "// bellek proposals " + "approve dup-x\nreturn 1"):
            self.assertTrue(self.red(self.pre(code)), code)

    def test_code_mode_zararsiz_gecer(self):
        self.assertFalse(self.red(self.pre("return await tools.catboost.deney({deney_id: 'x'})")))

    def test_eklenti_execute_aracini_kapiya_sorar(self):
        from pathlib import Path
        js = (Path(cli.__file__).parent / "hosts" / "opencode_plugin.js").read_text(encoding="utf-8")
        satir = next(s for s in js.splitlines() if s.startswith("const GATE_TOOLS"))
        self.assertIn('"execute"', satir)
