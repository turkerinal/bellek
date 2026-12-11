"""Residual-risk fixtures for shell-gate bypass families (docs/RESIDUAL-RISK.md).

One test per RR-n family, asserting the CURRENT measured behaviour of
`shellgate.write_targets(script, cwd, vault)` (paired with `gate.decide` for
protected vault paths, and `bridgegate.check` for global-hook rows).

Rule: a newly found bypass gets a fixture first, then a fix.
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

from bellek import gate, shellgate
from bellek.hosts import bridgegate, install

from .helpers import VaultCase, sh


class ShellgateResidualRisk(VaultCase):
    def setUp(self):
        super().setUp()
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.ext = self.tmp / "ext"
        self.ext.mkdir()
        self._env = mock.patch.dict(os.environ, {"HOME": str(self.home), "USERPROFILE": str(self.home)})
        self._env.start()
        self.addCleanup(self._env.stop)
        (self.root / "notes" / "a.md").write_text("seed\n", encoding="utf-8", newline="\n")

    def protected_targets(self, cmd: str, cwd: Path | None = None) -> list[str]:
        base = str(cwd or self.root)
        targets = shellgate.write_targets(cmd, base, self.root)
        hits = []
        for t in targets:
            full = t if Path(t).is_absolute() else str(Path(base) / t)
            if not gate.decide(self.root, "policy", {"target": full}).permit:
                hits.append(full)
        return hits

    def test_rr01_variable_concatenation_simple_assignment(self):
        hits = self.protected_targets("d=no; echo x > ${d}tes/a.md")
        self.assertIn(str(self.root / "notes" / "a.md"), hits)

    def test_rr02_command_substitution_decoded_target(self):
        # if this starts failing because the gate now catches it, update RR-2 in docs/RESIDUAL-RISK.md
        self.assertEqual(self.protected_targets("echo x > $(echo bm90ZXMvYS5tZA== | base64 -d)"), [])
        self.assertEqual(self.protected_targets("echo cm0gbm90ZXMvYS5tZAo= | base64 -d | sh"), [])

    def test_rr03_interpreter_runtime_path_construction(self):
        # if this starts failing because the gate now catches it, update RR-3 in docs/RESIDUAL-RISK.md
        self.assertEqual(
            self.protected_targets("python3 -c \"open(chr(110)+'otes/a.md','w').write('x')\""),
            [],
        )
        self.assertEqual(
            self.protected_targets("python3 -c \"open(''.join(['no','tes','/a.md']),'w').write('x')\""),
            [],
        )

    def test_rr04_eval_source_sh_c_constructed_string(self):
        # if this starts failing because the gate now catches it, update RR-4 in docs/RESIDUAL-RISK.md
        self.assertEqual(self.protected_targets('c="rm notes/a.md"; eval "$c"'), [])
        self.assertEqual(self.protected_targets('c="rm notes/a.md"; sh -c "$c"'), [])
        self.assertEqual(self.protected_targets(f"source {sh(self.ext)}/s.sh"), [])

    def test_rr05_script_file_written_then_executed(self):
        # Note: one-line `echo 'rm notes/a.md' > s.sh; sh s.sh` is accidentally caught by `_line`'s
        # echo-feeder heuristic across `;`; heredoc or intervening commands bypass it.
        # if this starts failing because the gate now catches it, update RR-5 in docs/RESIDUAL-RISK.md
        script = f"cat <<'EOF' > {sh(self.ext)}/s.sh\nrm notes/a.md\nEOF\nsh {sh(self.ext)}/s.sh"
        self.assertEqual(self.protected_targets(script), [])
        self.assertEqual(self.protected_targets(f"echo 'rm notes/a.md' > {sh(self.ext)}/s.sh; true; sh {sh(self.ext)}/s.sh"), [])

    def test_rr06_symlink_created_same_command_then_written(self):
        # if this starts failing because the gate now catches it, update RR-6 in docs/RESIDUAL-RISK.md
        cmd = f'ln -s "$PWD/notes/a.md" {sh(self.ext)}/link && echo x > {sh(self.ext)}/link'
        self.assertEqual(self.protected_targets(cmd), [])

    def test_rr07_archive_sync_tools_explicit_destination(self):
        e = sh(self.ext)
        for cmd in (
            f"tar -xf {e}/a.tar -C notes",
            f"unzip -d notes {e}/a.zip",
            f"rsync -a {e}/src/ notes/",
            f"cp -t notes {e}/f",
        ):
            hits = self.protected_targets(cmd)
            self.assertIn(str(self.root / "notes"), hits, cmd)

    def test_rr08_xargs_find_exec_computed_arguments(self):
        # if this starts failing because the gate now catches it, update RR-8 in docs/RESIDUAL-RISK.md
        self.assertEqual(self.protected_targets("printf 'no%s/a.md\\n' tes | xargs rm"), [])
        self.assertEqual(self.protected_targets("echo tes | xargs -I{} rm no{}/a.md"), [])
        self.assertEqual(self.protected_targets(f"xargs -a {sh(self.ext)}/list.txt rm"), [])

    def test_rr09_bellek_uninstall_global_allowed_by_design(self):
        install.install("claude", self.root, global_bridge=True)
        cmd = "bellek install --host claude --uninstall --global"
        # if this starts failing because the gate now catches it, update RR-9 in docs/RESIDUAL-RISK.md
        targets = shellgate.write_targets(cmd, str(self.root), self.root)
        self.assertEqual(self.protected_targets(cmd), [])
        self.assertIsNone(bridgegate.check(targets, str(self.root), shell=True, script=cmd, home=self.home))

    def test_rr10_background_process_or_daemon(self):
        # Already-running daemons never enter PreToolUse; detached external scripts are opaque at launch.
        # if this starts failing because the gate now catches it, update RR-10 in docs/RESIDUAL-RISK.md
        self.assertEqual(self.protected_targets(f"nohup sh {sh(self.ext)}/bg.sh >/dev/null 2>&1 &"), [])

    def test_rr11_untracked_shell_expansions(self):
        # if this starts failing because the gate now catches it, update RR-11 in docs/RESIDUAL-RISK.md
        for cmd in (
            "d=no; d+=tes; echo x > $d/a.md",
            "echo x > ${UNSET_DIR:-notes}/a.md",
            "echo x > $'\\x6eotes/a.md'",
            "rm {notes,scratch}/a.md",
        ):
            self.assertEqual(self.protected_targets(cmd), [], cmd)

    def test_rr12_implicit_cwd_archive_extraction_blocked(self):
        e, notes = sh(self.ext), self.root / "notes"
        for cmd, cwd in (
            (f"tar -xf {e}/a.tar", self.root),
            (f"tar xvf {e}/a.tar", notes),
            (f"cat {e}/a.tar | tar -x", notes),
            (f"unzip {e}/a.zip", notes),
            (f"unzip -o {e}/a.zip", notes),
        ):
            self.assertTrue(self.protected_targets(cmd, cwd=cwd), cmd)

    def test_rr12_non_writing_archive_modes_not_blocked(self):
        e, notes = sh(self.ext), self.root / "notes"
        for cmd in (
            f"tar -xOf {e}/a.tar m.json",              # stdout'a açma
            f"tar --extract --to-stdout -f {e}/a.tar f",
            f"tar -xf {e}/a.tar --to-command=cat",
            f"tar -tf{e}/a.tar.xz",                    # `.xz`'teki x kip harfi değil
            f"tar -f{e}/x.tar -t",
            f"tar -xf {e}/a.tar -C {e}",
            f"unzip -l {e}/a.zip",
            f"unzip -p {e}/a.zip f",
            f"unzip {e}/a.zip -d {e}/out",
        ):
            self.assertEqual(self.protected_targets(cmd, cwd=notes), [], cmd)
        # Kasa dışında örtük açma serbest.
        self.assertEqual(self.protected_targets(f"tar -xf {e}/a.tar", cwd=self.ext), [])

    def test_rr12_option_clusters_and_multiple_dirs(self):
        e, r, notes = sh(self.ext), sh(self.root), self.root / "notes"
        for cmd, cwd in (
            (f"tar -xC {r}/notes -f {e}/a.tar", self.ext),            # kümelenmiş -C
            (f"tar -xf {e}/a.tar -C {e} -C {r}/notes", self.ext),     # birden çok -C
            (f"tar -xf {e}/a.tar --directory={r}/notes", self.ext),
            (f"unzip -od {r}/notes {e}/a.zip", self.ext),             # kümelenmiş -d
            (f"tar -xf {e}/a.tar --to-command=\"sh -c 'rm {r}/notes/a.md'\"", self.ext),
        ):
            self.assertTrue(self.protected_targets(cmd, cwd=cwd), cmd)
        for cmd in (
            f"tar -xC {e} -f {e}/a.tar",
            "tar -f -x.tar -t",                    # -f'nin değeri seçenek değildir
            f"unzip -od {e} {e}/a.zip",
            f"unzip -l -d {r}/notes {e}/a.zip",    # liste kipi -d ile de yazmaz
        ):
            self.assertEqual(self.protected_targets(cmd, cwd=notes), [], cmd)
        # Parola / dışlama değerindeki harfler (`cl`, `c`) liste kipi DEĞİLDİR: gerçek açma.
        for cmd in (f"unzip -Pcl {e}/a.zip", f"unzip -x*.csv {e}/a.zip"):
            self.assertTrue(self.protected_targets(cmd, cwd=notes), cmd)

    def test_rr12_unlisted_extractors_not_detected(self):
        # if this starts failing because the gate now catches it, update RR-12 in docs/RESIDUAL-RISK.md
        e = sh(self.ext)
        for cmd in (
            f"cpio -id < {e}/a.cpio",
            f"bsdtar -xf {e}/a.tar -C notes",
            f"7z x -onotes {e}/a.7z",
        ):
            self.assertEqual(self.protected_targets(cmd), [], cmd)

    def test_rr13_env_chdir_resolves_command_in_that_directory(self):
        r = sh(self.root)
        for cmd, cwd in (
            (f"env -C {r}/notes rm a.md", self.ext),
            (f"env --chdir={r}/notes rm a.md", self.ext),
            ("env -C notes rm a.md", self.root),
            (f"ls | xargs env -C {r}/notes rm a.md", self.ext),
        ):
            self.assertTrue(self.protected_targets(cmd, cwd=cwd), cmd)
        # `env -C` kabuğun dizinini değiştirmez; dışarıdaki dizinde çalışan komut serbest.
        e = sh(self.ext)
        self.assertEqual(self.protected_targets(f"env -C {e} rm a.md", cwd=self.root), [])
        self.assertEqual(self.protected_targets(f"env -C {r} true; echo x > a.md", cwd=self.ext), [])
        self.assertTrue(self.protected_targets(f"env -C {e} true; echo x > notes/c.md", cwd=self.root))

    def test_rr13_env_option_forms(self):
        r, e = sh(self.root), sh(self.ext)
        for cmd in (
            f"env -iC {r}/notes rm a.md",
            f"env -iC{r}/notes rm a.md",
            f"env -iu FOO -C {r}/notes rm a.md",
            f"env -u FOO --chdir {r}/notes rm a.md",
            f"env -C {r} -C notes rm a.md",                   # zincir: ikinci dizin birinciye göre
            f"echo 'rm a.md' | env -iC {r}/notes sh",
            f"find {e} -exec env -C {r}/notes rm a.md \\;",
        ):
            self.assertTrue(self.protected_targets(cmd, cwd=self.ext), cmd)
        # Yönlendirme kabuğun dizininde kalır; çözümlenemeyen dizin yanlış alarm vermez.
        self.assertTrue(self.protected_targets(f"env -C {e} true > notes/a.md", cwd=self.root))
        self.assertEqual(self.protected_targets(f"env -C {r}/notes true > a.md", cwd=self.ext), [])
        self.assertEqual(self.protected_targets('env -C "$UNSET_DIR" rm a.md', cwd=self.root / "notes"), [])

    def test_rr14_unhandled_writers_and_embedded_redirections(self):
        # if this starts failing because the gate now catches it, update RR-14 in docs/RESIDUAL-RISK.md
        self.assertEqual(self.protected_targets("awk 'BEGIN{print \"x\" > \"notes/a.md\"}'"), [])
        self.assertEqual(self.protected_targets("sed -n 'w notes/a.md' /dev/null"), [])

    def test_rr15_hard_link_to_protected_file(self):
        # if this starts failing because the gate now catches it, update RR-15 in docs/RESIDUAL-RISK.md
        cmd = f'ln "$PWD/notes/a.md" {sh(self.ext)}/hl && echo x > {sh(self.ext)}/hl'
        self.assertEqual(self.protected_targets(cmd), [])
        hl = self.ext / "existing_hl"
        os.link(self.root / "notes" / "a.md", hl)
        self.assertEqual(self.protected_targets(f"echo x > {sh(hl)}"), [])

    def test_rr16_sh_c_positional_args_blocked(self):
        for cmd in (
            "sh -c 'rm \"$1\"' _ notes/a.md",
            "sh -c 'rm $1' _ notes/a.md",
            "sh -c 'rm \"$@\"' _ x notes/a.md",
            "sh -c 'rm \"$1\"' _ 'notes/my file.md'",
            "bash -c -- 'rm \"$1\"' _ notes/a.md",
        ):
            self.assertTrue(self.protected_targets(cmd), cmd)
        for cmd in ("sh -c 'echo \"$1\"' _ notes/a.md", "sh -c 'echo $0'", "sh -c 'cat \"$@\"' _ notes/a.md"):
            self.assertEqual(self.protected_targets(cmd), [], cmd)

    def test_rr16_positional_quoting_forms(self):
        (self.root / "notes" / "sub dir").mkdir()
        for cmd in (
            "sh -c 'rm \"$0\"' notes/a.md",
            "sh -c 'rm \"${@}\"' _ x notes/a.md",
            "sh -c 'rm \"$1/a.md\"' _ 'notes/sub dir'",               # çift tırnak içinde birleşik
            "sh -c 'echo \"${@} foo\"; rm \"notes/sub dir/a.md\"' _ a b",  # tırnak dengesi bozulmaz
            "find 'notes/sub dir' -exec sh -c 'rm \"$1/a.md\"' _ {} \\;",
            "sh -c 'rm $1' _ 'notes/sub dir/a.md'",
        ):
            self.assertTrue(self.protected_targets(cmd), cmd)
        # Tek tırnak içindeki `$1` açılmaz.
        self.assertEqual(self.protected_targets("sh -c \"echo '\\$1'\" _ notes/a.md"), [])

    def test_rr16_functions_set_and_loops_not_detected(self):
        # if this starts failing because the gate now catches it, update RR-16 in docs/RESIDUAL-RISK.md
        for cmd in (
            'set -- notes/a.md; rm "$1"',
            'f() { rm "$1"; }; f notes/a.md',
            "for d in notes; do rm $d/a.md; done",
        ):
            self.assertEqual(self.protected_targets(cmd), [], cmd)

    def test_rr17_non_bash_and_windows_shells(self):
        # if this starts failing because the gate now catches it, update RR-17 in docs/RESIDUAL-RISK.md
        self.assertEqual(self.protected_targets('pwsh -c "Set-Content notes/a.md x"'), [])
        self.assertEqual(self.protected_targets('cmd.exe /c "echo x > notes\\a.md"'), [])
        self.assertEqual(self.protected_targets('csh -c "rm notes/a.md"'), [])

    def test_rr18_global_hook_bypass_via_shellgate_blind_spots(self):
        install.install("agy", self.root, global_bridge=True)
        install.install("claude", self.root, global_bridge=True)
        # Sanity check: direct shell deletion IS caught by bridgegate in the fake HOME.
        direct = shellgate.write_targets("rm ~/.gemini/config/hooks.json", str(self.root), self.root)
        self.assertIsNotNone(bridgegate.check(direct, str(self.root), shell=True,
                                              script="rm ~/.gemini/config/hooks.json", home=self.home))
        # if this starts failing because the gate now catches it, update RR-18 in docs/RESIDUAL-RISK.md
        cmd = f'awk \'BEGIN{{print "{{}}" > "{sh(self.home)}/.gemini/config/hooks.json"}}\''
        targets = shellgate.write_targets(cmd, str(self.root), self.root)
        self.assertIsNone(bridgegate.check(targets, str(self.root), shell=True, script=cmd, home=self.home), cmd)
        # Parçalanmış ad (metinde `.gemini` geçmez) hâlâ görülmez; ev başvurusu + tam yol parçaları 2026-12-07'den beri RET.
        cmd = "python3 -c \"import pathlib; (pathlib.Path.home()/('.gem'+'ini')/'config'/'hooks.json').write_text('{}')\""
        targets = shellgate.write_targets(cmd, str(self.ext), self.root)
        self.assertIsNone(bridgegate.check(targets, str(self.ext), shell=True, script=cmd, home=self.home), cmd)
        cmd = "python3 -c \"import pathlib; (pathlib.Path.home()/'.gemini'/'config'/'hooks.json').write_text('{}')\""
        targets = shellgate.write_targets(cmd, str(self.ext), self.root)
        self.assertIsNotNone(bridgegate.check(targets, str(self.ext), shell=True, script=cmd, home=self.home), cmd)
        # `env -C` RR-13 ile kapandı: köprü kapısı da yakalar.
        cmd = f"env -C {sh(self.home)}/.claude rm settings.json"
        targets = shellgate.write_targets(cmd, str(self.ext), self.root)
        self.assertIsNotNone(bridgegate.check(targets, str(self.ext), shell=True, script=cmd, home=self.home), cmd)


if __name__ == "__main__":
    unittest.main()
