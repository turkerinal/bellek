"""Hermes eklentisi (`hosts/hermes_plugin.py`): kanca süreci çağrısı taklit edilir. İlk turda oturum kartı + istem,
sonraki turlarda yalnız istem; bozuk ya da beklenmedik kanca çıktısı turu düşürmez, bağlamsız tura döner;
`BELLEK_KANCA=0` hiçbir süreç başlatmaz; motor yoksa eklenti kanca kaydetmez.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bellek.hosts import hermes_plugin as hp


def _cikti(metin):
    return subprocess.CompletedProcess([], 0, json.dumps({"hookSpecificOutput": {"additionalContext": metin}}), "")


class Hermes(unittest.TestCase):
    def setUp(self):
        e = mock.patch.dict(os.environ, {"BELLEK_KANCA": ""})
        e.start()
        self.addCleanup(e.stop)

    def test_ilk_tur_kart_ve_istem_sonra_yalniz_istem(self):
        olaylar = []

        def run(cmd, input, **kw):  # noqa: A002
            olaylar.append(json.loads(input)["hook_event_name"])
            return _cikti(olaylar[-1])
        with mock.patch.object(hp.subprocess, "run", side_effect=run):
            h = hp.make_hooks()
            self.assertEqual(h["pre_llm_call"](session_id="s1", user_message="merhaba"),
                             {"context": "SessionStart\n\nUserPromptSubmit"})
            self.assertEqual(h["pre_llm_call"](session_id="s1", user_message="ikinci"), {"context": "UserPromptSubmit"})
            h["on_session_finalize"](session_id="s1")
            h["pre_llm_call"](session_id="s1", user_message="yeniden")
        self.assertEqual(olaylar, ["SessionStart", "UserPromptSubmit", "UserPromptSubmit", "SessionEnd",
                                   "SessionStart", "UserPromptSubmit"])

    def test_bozuk_cikti_turu_dusurmez(self):
        for stdout in ("", "bozuk", "[]", '{"hookSpecificOutput": "metin"}',
                       '{"hookSpecificOutput": {"additionalContext": {"x": 1}}}',
                       '{"hookSpecificOutput": {"additionalContext": 5}}'):
            with self.subTest(stdout), mock.patch.object(
                    hp.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout, "")):
                self.assertIsNone(hp.make_hooks()["pre_llm_call"](session_id="s", user_message="x"))

    def test_zaman_asimi_ve_os_hatasi_baglamsiz(self):
        for exc in (subprocess.TimeoutExpired("x", 6), OSError("yok")):
            with self.subTest(exc=type(exc).__name__), mock.patch.object(hp.subprocess, "run", side_effect=exc):
                self.assertEqual(hp._run({"hook_event_name": "SessionStart"}), "")

    def test_oturum_kimligi_yoksa_cagri_yok(self):
        with mock.patch.object(hp.subprocess, "run") as run:
            h = hp.make_hooks()
            self.assertIsNone(h["pre_llm_call"](user_message="x"))
            self.assertIsNone(h["pre_llm_call"](session_id=5))
            h["on_session_finalize"]()
        run.assert_not_called()

    def test_susturulmus_kanca_surec_baslatmaz(self):
        with mock.patch.dict(os.environ, {"BELLEK_KANCA": "0"}), mock.patch.object(hp.subprocess, "run") as run:
            h = hp.make_hooks()
            self.assertIsNone(h["pre_llm_call"](session_id="s", user_message="x"))
            self.assertIsNone(h["on_session_finalize"](session_id="s"))
            self.assertEqual(hp._run({}), "")
        run.assert_not_called()

    def test_motor_yoksa_kayit_yok(self):
        ctx = mock.Mock()
        with tempfile.TemporaryDirectory() as td, mock.patch.object(hp, "LAUNCHER", Path(td) / "yok"):
            hp.register(ctx)
        ctx.register_hook.assert_not_called()
        with tempfile.TemporaryDirectory() as td:
            l = Path(td) / "bellek"
            l.write_text("", encoding="utf-8", newline="")
            with mock.patch.object(hp, "LAUNCHER", l):
                hp.register(ctx)
        self.assertEqual(sorted(c.args[0] for c in ctx.register_hook.call_args_list),
                         ["on_session_finalize", "pre_llm_call"])


if __name__ == "__main__":
    unittest.main()
